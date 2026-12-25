// Package testlookup provides a Go client for streaming test execution events
// to a TestLookup server in real-time.
//
// # Quick start
//
//	reporter, err := testlookup.New(testlookup.Config{
//	    BaseURL:   "http://localhost:8000",
//	    Token:     "<jwt>",
//	    ProjectID: "<uuid>",
//	})
//	if err != nil {
//	    log.Fatal(err)
//	}
//
//	session, err := reporter.StartSession(ctx, testlookup.SessionOptions{
//	    BuildNumber: "build-42",
//	    Branch:      "main",
//	})
//	if err != nil {
//	    log.Fatal(err)
//	}
//	defer session.Close(ctx)
//
//	session.Record(ctx, "TestLogin",    testlookup.Passed, 120, testlookup.RecordOptions{})
//	session.Record(ctx, "TestCheckout", testlookup.Failed, 340, testlookup.RecordOptions{
//	    Error: "assertion failed: expected status 200, got 500",
//	})
//
// # Login helper
//
//	token, err := testlookup.Login(ctx, "http://localhost:8000", "<username>", "<password>")
//
// # Environment variable fallback
//
// If Config fields are empty, the client reads from environment variables:
//
//	TESTLOOKUP_URL          - server base URL
//	TESTLOOKUP_TOKEN        - JWT access token
//	TESTLOOKUP_PROJECT_ID   - target project UUID
//	TESTLOOKUP_BUILD        - build identifier
//	TESTLOOKUP_BRANCH       - git branch
//	TESTLOOKUP_COMMIT       - git commit SHA
package testlookup

import (
	"bytes"
	"context"
	"crypto/rand"
	"encoding/binary"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"math"
	"net/http"
	"net/url"
	"os"
	"strings"
	"sync"
	"sync/atomic"
	"time"
)

// ── Constants ─────────────────────────────────────────────────────────────────

const (
	defaultBatchSize        = 50
	maxBatchSize            = 1_000
	defaultBatchInterval    = 100 * time.Millisecond
	defaultConnectTimeout   = 10 * time.Second
	defaultRequestTimeout   = 30 * time.Second
	maxRetries              = 5
	retryBaseDelay          = 500 * time.Millisecond
	maxQueueSize            = 50_000
)

// ── Status constants ──────────────────────────────────────────────────────────

type TestStatus string

const (
	Passed  TestStatus = "PASSED"
	Failed  TestStatus = "FAILED"
	Skipped TestStatus = "SKIPPED"
	Broken  TestStatus = "BROKEN"
)

// ── Config ────────────────────────────────────────────────────────────────────

// Config holds reporter configuration. Empty string fields fall back to
// the corresponding environment variable (see package doc).
type Config struct {
	// BaseURL is the TestLookup server URL, e.g. "http://localhost:8000".
	BaseURL string
	// Token is the JWT access token from /api/v1/auth/login.
	Token string
	// ProjectID is the target project UUID.
	ProjectID string
	// ClientName is a human-readable label for this machine (default: os.Hostname()).
	ClientName string
	// Framework is the test framework name (default: "go").
	Framework string
	// SuiteName is the run-level suite identifier applied as a default to every
	// Record call. Resolves from testlookup.suite (preferred) with
	// testlookup.launch as the documented fallback when loaded via LoadConfig.
	SuiteName string
	// ReleaseName is the release this test run belongs to. Sent on session
	// create. Blank → server falls back to the project's default release.
	ReleaseName string
	// BatchSize is the number of events per flush (default: 50, max: 1000).
	BatchSize int
	// BatchInterval is the time between periodic flushes (default: 100ms).
	BatchInterval time.Duration
	// HTTPClient is a custom HTTP client (optional). If nil, a default is used.
	HTTPClient *http.Client
}

func (c *Config) withDefaults() Config {
	out := *c
	if out.BaseURL == ""    { out.BaseURL    = env("TESTLOOKUP_URL", "") }
	if out.Token == ""      { out.Token      = env("TESTLOOKUP_TOKEN", "") }
	if out.ProjectID == ""  { out.ProjectID  = env("TESTLOOKUP_PROJECT_ID", "") }
	if out.ClientName == "" { out.ClientName, _ = os.Hostname() }
	if out.Framework == ""  { out.Framework  = "go" }
	if out.SuiteName == ""  {
		// testlookup.suite wins; testlookup.launch is the documented fallback.
		out.SuiteName = env("TESTLOOKUP_SUITE", env("TESTLOOKUP_LAUNCH", ""))
	}
	if out.ReleaseName == "" { out.ReleaseName = env("TESTLOOKUP_RELEASE", "") }
	if out.BatchSize <= 0   { out.BatchSize  = defaultBatchSize }
	if out.BatchSize > maxBatchSize { out.BatchSize = maxBatchSize }
	if out.BatchInterval <= 0 { out.BatchInterval = defaultBatchInterval }
	if out.HTTPClient == nil {
		out.HTTPClient = newHTTPClient()
	} else if out.HTTPClient.CheckRedirect == nil {
		// A caller's client keeps its transport, jar and timeout; it gets the
		// same-origin redirect policy on a copy unless it brings its own.
		withPolicy := *out.HTTPClient
		withPolicy.CheckRedirect = sameOriginRedirect
		out.HTTPClient = &withPolicy
	}
	out.BaseURL = strings.TrimRight(out.BaseURL, "/")
	return out
}

// ── HTTP client and redirect policy ──────────────────────────────────────────

const maxRedirects = 10

// newHTTPClient is the SDK's default client: request timeouts, and redirects
// followed only on the configured server's own origin.
func newHTTPClient() *http.Client {
	return &http.Client{
		Timeout:       defaultRequestTimeout,
		CheckRedirect: sameOriginRedirect,
		Transport: &http.Transport{
			ResponseHeaderTimeout: defaultRequestTimeout,
			TLSHandshakeTimeout:   defaultConnectTimeout,
		},
	}
}

// loginClient serves Login, which has no Config to take a client from.
var loginClient = newHTTPClient()

// redirectRefusedError is returned when the server answers with a redirect to
// another origin. Nothing is sent to that origin.
type redirectRefusedError struct {
	from, to string
}

func (e *redirectRefusedError) Error() string {
	return fmt.Sprintf(
		"testlookup: %s answered with a redirect to another host (%s); the request and its credentials "+
			"were not sent there. Set the TestLookup URL to the final URL of the server", e.from, e.to)
}

// sameOriginRedirect follows a redirect only when its target has the same
// scheme, host and port as the first request (the configured BaseURL). So a
// path or trailing-slash redirect keeps working, and the token, the session
// token and the login form never leave the configured server; https is never
// downgraded to http. Go would otherwise re-send custom headers such as
// X-Session-Token, and the body on a 307 / 308, to the new host.
func sameOriginRedirect(req *http.Request, via []*http.Request) error {
	if len(via) == 0 {
		return nil
	}
	if !sameOrigin(via[0].URL, req.URL) {
		return &redirectRefusedError{from: originOf(via[0].URL), to: originOf(req.URL)}
	}
	if len(via) >= maxRedirects {
		return fmt.Errorf("testlookup: stopped after %d redirects", maxRedirects)
	}
	return nil
}

func sameOrigin(a, b *url.URL) bool {
	return strings.EqualFold(a.Scheme, b.Scheme) &&
		strings.EqualFold(a.Hostname(), b.Hostname()) &&
		effectivePort(a) == effectivePort(b)
}

func effectivePort(u *url.URL) string {
	if port := u.Port(); port != "" {
		return port
	}
	switch strings.ToLower(u.Scheme) {
	case "https":
		return "443"
	case "http":
		return "80"
	}
	return ""
}

// originOf is scheme://host[:port] for an error message: no path, query or userinfo.
func originOf(u *url.URL) string {
	return strings.ToLower(u.Scheme) + "://" + u.Host
}

// ── SessionOptions ────────────────────────────────────────────────────────────

type SessionOptions struct {
	BuildNumber string
	RunID       string
	Branch      string
	CommitHash  string
	MachineID   string
	TotalTests  int // 0 = unknown
	// LaunchName is the human-readable launch label (analogous to ReportPortal's rp.launch).
	// When empty the server falls back to BuildNumber for display.
	LaunchName string
	// SuiteName overrides the reporter-level Config.SuiteName for this session.
	// Sent to the server on session create so LiveSession.suite_name and the
	// resulting TestRun.primary_suite_name carry it.
	SuiteName string
	// ReleaseName overrides Config.ReleaseName for this session. Blank →
	// server falls back to the project's default release.
	ReleaseName string
	// CI context (US-4.3b). Auto-detected from standard CI env vars (GitHub
	// Actions, GitLab CI, Jenkins, Azure DevOps, CircleCI) when left empty;
	// explicit values here — or TESTLOOKUP_CI_* env overrides — always win.
	CIProvider string
	// CIRepo is the repository as "org/name" (overrides auto-detection).
	CIRepo string
	// PRNumber is the pull/merge request number, >= 1 (overrides auto-detection).
	PRNumber int
	// CIActor is the CI user that triggered the run (overrides auto-detection).
	CIActor string
	// CIRunURL deep-links back to the CI job (overrides auto-detection).
	CIRunURL string
	Metadata map[string]interface{}
}

// ── RecordOptions ─────────────────────────────────────────────────────────────

type RecordOptions struct {
	SuiteName  string
	ClassName  string
	Error      string
	StackTrace string
	Tags       []string
	Metadata   map[string]interface{}
	// StartedAt is when the test began (EXEC-01). The event's timestamp_ms,
	// taken when Record is called, is its finish. Zero = not sent; servers
	// that predate the field ignore it.
	StartedAt time.Time
}

// ── Reporter ──────────────────────────────────────────────────────────────────

// Reporter creates and manages live execution sessions.
type Reporter struct {
	cfg Config
}

// New creates a new Reporter. Returns an error if required fields are missing.
func New(cfg Config) (*Reporter, error) {
	c := cfg.withDefaults()
	if c.BaseURL == "" || c.Token == "" || c.ProjectID == "" {
		return nil, fmt.Errorf("testlookup: BaseURL, Token, and ProjectID are required")
	}
	return &Reporter{cfg: c}, nil
}

// StartSession registers a new live session with the server and returns
// a *Session ready for recording events.
func (r *Reporter) StartSession(ctx context.Context, opts SessionOptions) (*Session, error) {
	payload := map[string]interface{}{
		"project_id":  r.cfg.ProjectID,
		"client_name": r.cfg.ClientName,
		"framework":   r.cfg.Framework,
		"machine_id":  coalesce(opts.MachineID, r.cfg.ClientName),
	}
	if opts.BuildNumber != "" { payload["build_number"] = opts.BuildNumber }
	if opts.RunID       != "" { payload["run_id"]       = opts.RunID }
	if opts.Branch      != "" { payload["branch"]       = opts.Branch }
	if opts.CommitHash  != "" { payload["commit_hash"]  = opts.CommitHash }
	if opts.TotalTests   > 0  { payload["total_tests"]  = opts.TotalTests }
	if opts.LaunchName  != "" { payload["launch_name"]  = opts.LaunchName }
	// Per-session override beats the reporter-level Config.SuiteName.
	sessionSuite := opts.SuiteName
	if sessionSuite == "" { sessionSuite = r.cfg.SuiteName }
	if sessionSuite != "" { payload["suite_name"] = sessionSuite }
	// Same precedence for release_name: opts > Config > server default.
	sessionRelease := opts.ReleaseName
	if sessionRelease == "" { sessionRelease = r.cfg.ReleaseName }
	if sessionRelease != "" { payload["release_name"] = sessionRelease }
	if opts.Metadata    != nil { payload["metadata"]    = opts.Metadata }

	// CI context (US-4.3b): auto-detection < TESTLOOKUP_CI_* env overrides
	// < explicit SessionOptions values. Only known fields are sent.
	ci := resolveCIContext(os.Getenv, CIContext{
		Provider: opts.CIProvider,
		Repo:     opts.CIRepo,
		PRNumber: opts.PRNumber,
		Actor:    opts.CIActor,
		RunURL:   opts.CIRunURL,
	})
	if ci.Provider != "" { payload["ci_provider"] = ci.Provider }
	if ci.Repo     != "" { payload["ci_repo"]     = ci.Repo }
	if ci.PRNumber >= 1  { payload["pr_number"]   = ci.PRNumber }
	if ci.Actor    != "" { payload["ci_actor"]    = ci.Actor }
	if ci.RunURL   != "" { payload["ci_run_url"]  = ci.RunURL }

	var result struct {
		SessionID    string `json:"session_id"`
		SessionToken string `json:"session_token"`
		RunID        string `json:"run_id"`
	}
	if err := r.jsonRequest(ctx, http.MethodPost, "/api/v1/stream/sessions", payload, &result); err != nil {
		return nil, fmt.Errorf("testlookup: start session: %w", err)
	}

	s := &Session{
		SessionID:    result.SessionID,
		RunID:        result.RunID,
		sessionToken: result.SessionToken,
		suiteName:    sessionSuite,
		reporter:     r,
		buffer:       make([]liveEvent, 0, r.cfg.BatchSize),
		stopCh:       make(chan struct{}),
	}

	s.wg.Add(1)
	go s.flushLoop()

	return s, nil
}

// CloseSession marks a session as complete on the server, triggering the AI
// analysis pipeline. Called automatically by Session.Close().
func (r *Reporter) CloseSession(ctx context.Context, sessionID string) error {
	req, err := http.NewRequestWithContext(
		ctx, http.MethodDelete,
		r.cfg.BaseURL+"/api/v1/stream/sessions/"+sessionID, nil,
	)
	if err != nil {
		return err
	}
	req.Header.Set("Authorization", "Bearer "+r.cfg.Token)
	resp, err := r.cfg.HTTPClient.Do(req)
	if err != nil {
		return err
	}
	resp.Body.Close()
	if resp.StatusCode != http.StatusNoContent && resp.StatusCode != http.StatusOK {
		return fmt.Errorf("HTTP %d", resp.StatusCode)
	}
	return nil
}

// Login obtains a JWT access token via username/password. The request has a
// 30-second timeout, and a redirect to another host is an error (the form is
// never sent there): pass the server's final URL.
//
//	token, err := testlookup.Login(ctx, "http://localhost:8000", "<username>", "<password>")
func Login(ctx context.Context, baseURL, username, password string) (string, error) {
	form := url.Values{"username": {username}, "password": {password}}
	req, err := http.NewRequestWithContext(
		ctx, http.MethodPost,
		strings.TrimRight(baseURL, "/")+"/api/v1/auth/login",
		strings.NewReader(form.Encode()),
	)
	if err != nil {
		return "", err
	}
	req.Header.Set("Content-Type", "application/x-www-form-urlencoded")

	resp, err := loginClient.Do(req)
	if err != nil {
		return "", fmt.Errorf("testlookup: login request: %w", err)
	}
	defer resp.Body.Close()

	if resp.StatusCode != http.StatusOK {
		body, _ := io.ReadAll(resp.Body)
		return "", fmt.Errorf("testlookup: login failed (%d): %s", resp.StatusCode, body)
	}

	var result struct {
		AccessToken string `json:"access_token"`
	}
	if err := json.NewDecoder(resp.Body).Decode(&result); err != nil {
		return "", fmt.Errorf("testlookup: login decode: %w", err)
	}
	return result.AccessToken, nil
}

// ── Session ───────────────────────────────────────────────────────────────────

// Session represents an active test execution run.
// All methods are safe for concurrent use from multiple goroutines.
type Session struct {
	// SessionID is the server-assigned session UUID.
	SessionID string
	// RunID is the server-assigned run UUID (used in event batches).
	RunID string

	sessionToken string
	// suiteName is the resolved run-level suite identifier, applied as the
	// default on every Record call that doesn't supply its own SuiteName.
	suiteName    string
	reporter     *Reporter

	mu     sync.Mutex
	buffer []liveEvent

	stopCh chan struct{}
	closeOnce    sync.Once
	closeErr     error
	wg     sync.WaitGroup

	statSent   atomic.Int64
	statFailed atomic.Int64
}

// Record records a single test result.
//
//	session.Record(ctx, "TestLogin", testlookup.Passed, 120, testlookup.RecordOptions{})
//	session.Record(ctx, "TestCheckout", testlookup.Failed, 340, testlookup.RecordOptions{
//	    Error: "expected 200, got 500",
//	    SuiteName: "checkout_suite",
//	})
func (s *Session) Record(ctx context.Context, testName string, status TestStatus, durationMs int64, opts RecordOptions) {
	event := liveEvent{
		EventType:   "test_result",
		TestName:    testName,
		Status:      string(status),
		DurationMs:  durationMs,
		TimestampMs: time.Now().UnixMilli(),
	}
	// Per-call SuiteName wins; otherwise inherit the session-level suite
	// resolved from Config.SuiteName / testlookup.suite / testlookup.launch.
	effectiveSuite := opts.SuiteName
	if effectiveSuite == "" { effectiveSuite = s.suiteName }
	if effectiveSuite   != "" { event.SuiteName    = effectiveSuite }
	if opts.ClassName  != "" { event.ClassName    = opts.ClassName }
	if opts.Error      != "" { event.ErrorMessage = opts.Error }
	if opts.StackTrace != "" { event.StackTrace   = opts.StackTrace }
	if len(opts.Tags)   > 0  { event.Tags         = opts.Tags }
	if opts.Metadata   != nil { event.Metadata    = opts.Metadata }
	if !opts.StartedAt.IsZero() { event.StartedAtMs = opts.StartedAt.UnixMilli() }

	s.enqueue(ctx, event)
}

// Log records a log message (not a test result).
func (s *Session) Log(ctx context.Context, message, level string) {
	if level == "" {
		level = "INFO"
	}
	s.enqueue(ctx, liveEvent{
		EventType:   "log",
		TimestampMs: time.Now().UnixMilli(),
		Metadata:    map[string]interface{}{"level": level, "message": message},
	})
}

// Metric records a numeric metric (e.g. memory usage, response time).
func (s *Session) Metric(ctx context.Context, name string, value float64, unit string) {
	s.enqueue(ctx, liveEvent{
		EventType:   "metric",
		TestName:    name,
		DurationMs:  int64(value),
		TimestampMs: time.Now().UnixMilli(),
		Metadata:    map[string]interface{}{"value": value, "unit": unit},
	})
}

// Stats returns the number of successfully sent and failed events.
func (s *Session) Stats() (sent, failed int64) {
	return s.statSent.Load(), s.statFailed.Load()
}

// Close flushes remaining events, stops the background flusher, and closes
// the session on the server. Always call Close (or defer it) after recording.
// Calling it again does nothing and returns the first call's result, so an
// explicit Close and a deferred one can be used together.
func (s *Session) Close(ctx context.Context) error {
	s.closeOnce.Do(func() { s.closeErr = s.close(ctx) })
	return s.closeErr
}

func (s *Session) close(ctx context.Context) error {
	// Signal background flusher to stop and wait for it
	close(s.stopCh)
	s.wg.Wait()

	// Final flush of whatever is still in the buffer
	s.mu.Lock()
	remaining := make([]liveEvent, len(s.buffer))
	copy(remaining, s.buffer)
	s.buffer = s.buffer[:0]
	s.mu.Unlock()

	for len(remaining) > 0 {
		n := maxBatchSize
		if n > len(remaining) {
			n = len(remaining)
		}
		s.postBatch(ctx, remaining[:n])
		remaining = remaining[n:]
	}

	return s.reporter.CloseSession(ctx, s.SessionID)
}

// ── Internal ──────────────────────────────────────────────────────────────────

func (s *Session) enqueue(ctx context.Context, event liveEvent) {
	s.mu.Lock()
	s.buffer = append(s.buffer, event)
	overflow := len(s.buffer) >= s.reporter.cfg.BatchSize
	s.mu.Unlock()

	if overflow {
		// Trigger an eager flush without blocking the caller
		go func() {
			s.flushOnce(ctx)
		}()
	}
}

func (s *Session) flushLoop() {
	defer s.wg.Done()
	ticker := time.NewTicker(s.reporter.cfg.BatchInterval)
	defer ticker.Stop()

	for {
		select {
		case <-ticker.C:
			s.flushOnce(context.Background())
		case <-s.stopCh:
			return
		}
	}
}

func (s *Session) flushOnce(ctx context.Context) {
	s.mu.Lock()
	if len(s.buffer) == 0 {
		s.mu.Unlock()
		return
	}
	n := s.reporter.cfg.BatchSize
	if n > len(s.buffer) {
		n = len(s.buffer)
	}
	batch := make([]liveEvent, n)
	copy(batch, s.buffer[:n])
	s.buffer = s.buffer[n:]
	s.mu.Unlock()

	s.postBatch(ctx, batch)
}

func (s *Session) postBatch(ctx context.Context, events []liveEvent) {
	// Generate once before marshaling/retrying. The server derives each stable
	// event ID from this batch ID and the event's list index.
	payload := batchPayload{
		SessionID: s.SessionID,
		RunID:     s.RunID,
		BatchID:   newProtocolID(),
		Events:    events,
	}
	body, err := json.Marshal(payload)
	if err != nil {
		s.statFailed.Add(int64(len(events)))
		return
	}

	for attempt := 1; attempt <= maxRetries; attempt++ {
		req, err := http.NewRequestWithContext(
			ctx, http.MethodPost,
			s.reporter.cfg.BaseURL+"/api/v1/stream/events/batch",
			bytes.NewReader(body),
		)
		if err != nil {
			s.statFailed.Add(int64(len(events)))
			return
		}
		req.Header.Set("Content-Type", "application/json")
		req.Header.Set("X-Session-Token", s.sessionToken)

		resp, err := s.reporter.cfg.HTTPClient.Do(req)
		var refused *redirectRefusedError
		if errors.As(err, &refused) {
			// The next attempt would be redirected the same way: no retry.
			// Counted as failed (Stats), like a refused session token.
			s.statFailed.Add(int64(len(events)))
			return
		}
		if err == nil {
			defer resp.Body.Close()
			if resp.StatusCode == http.StatusUnauthorized {
				io.Copy(io.Discard, resp.Body)
				s.statFailed.Add(int64(len(events)))
				return
			}
			if resp.StatusCode == http.StatusAccepted || resp.StatusCode == http.StatusOK {
				var result struct{ Accepted int `json:"accepted"` }
				if json.NewDecoder(resp.Body).Decode(&result) == nil && result.Accepted > 0 {
					s.statSent.Add(int64(result.Accepted))
				} else {
					s.statSent.Add(int64(len(events)))
				}
				return
			}
			io.Copy(io.Discard, resp.Body)
		}

		delay := time.Duration(float64(retryBaseDelay) * math.Pow(2, float64(attempt-1)))
		if attempt == maxRetries {
			s.statFailed.Add(int64(len(events)))
			return
		}
		select {
		case <-time.After(delay):
		case <-ctx.Done():
			s.statFailed.Add(int64(len(events)))
			return
		}
	}
}

// ── Reporter helpers ──────────────────────────────────────────────────────────

func (r *Reporter) jsonRequest(ctx context.Context, method, path string, payload interface{}, result interface{}) error {
	body, err := json.Marshal(payload)
	if err != nil {
		return err
	}

	req, err := http.NewRequestWithContext(ctx, method, r.cfg.BaseURL+path, bytes.NewReader(body))
	if err != nil {
		return err
	}
	req.Header.Set("Content-Type", "application/json")
	req.Header.Set("Authorization", "Bearer "+r.cfg.Token)

	resp, err := r.cfg.HTTPClient.Do(req)
	if err != nil {
		return err
	}
	defer resp.Body.Close()

	if resp.StatusCode < 200 || resp.StatusCode >= 300 {
		b, _ := io.ReadAll(resp.Body)
		return fmt.Errorf("HTTP %d: %s", resp.StatusCode, b)
	}

	if result != nil {
		return json.NewDecoder(resp.Body).Decode(result)
	}
	return nil
}

// ── Wire types ────────────────────────────────────────────────────────────────

type liveEvent struct {
	EventType    string                 `json:"event_type"`
	TestName     string                 `json:"test_name,omitempty"`
	Status       string                 `json:"status,omitempty"`
	DurationMs   int64                  `json:"duration_ms,omitempty"`
	TimestampMs  int64                  `json:"timestamp_ms"`
	SuiteName    string                 `json:"suite_name,omitempty"`
	ClassName    string                 `json:"class_name,omitempty"`
	ErrorMessage string                 `json:"error_message,omitempty"`
	StackTrace   string                 `json:"stack_trace,omitempty"`
	Tags         []string               `json:"tags,omitempty"`
	Metadata     map[string]interface{} `json:"metadata,omitempty"`
	StartedAtMs  int64                  `json:"started_at_ms,omitempty"`
}

type batchPayload struct {
	SessionID string      `json:"session_id"`
	RunID     string      `json:"run_id"`
	BatchID   string      `json:"batch_id"`
	Events    []liveEvent `json:"events"`
}

// ── Utilities ─────────────────────────────────────────────────────────────────

var protocolIDFallback atomic.Uint64

// newProtocolID returns an RFC 4122 version 4 UUID. Existing public Record APIs
// cannot surface entropy errors, so the OS-random failure path fills the UUID
// bytes from a process-local timestamp/counter pair.
func newProtocolID() string {
	var value [16]byte
	if _, err := rand.Read(value[:]); err != nil {
		binary.BigEndian.PutUint64(value[0:8], uint64(time.Now().UnixNano()))
		binary.BigEndian.PutUint64(value[8:16], protocolIDFallback.Add(1))
	}
	value[6] = (value[6] & 0x0f) | 0x40
	value[8] = (value[8] & 0x3f) | 0x80
	encoded := hex.EncodeToString(value[:])
	return fmt.Sprintf(
		"%s-%s-%s-%s-%s",
		encoded[0:8], encoded[8:12], encoded[12:16], encoded[16:20], encoded[20:32],
	)
}

func env(key, defaultVal string) string {
	if v := os.Getenv(key); v != "" {
		return v
	}
	return defaultVal
}

func coalesce(vals ...string) string {
	for _, v := range vals {
		if v != "" {
			return v
		}
	}
	return ""
}
