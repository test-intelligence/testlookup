package testlookup

// The `go test` integration (TestReporter, RunSuite, RecordTest and friends) had
// never run in a test. What it promises a user: every finished test is reported
// with its real outcome, and the run is reported under the build CI named.

import (
	"context"
	"fmt"
	"net/http"
	"os"
	"os/exec"
	"runtime"
	"strings"
	"testing"
	"time"
)

const runSuiteHelper = "TESTLOOKUP_TEST_RUNSUITE_HELPER"

// TestMain lets this test binary re-run itself through RunSuite, which ends in
// os.Exit and so cannot be called from inside a test.
func TestMain(m *testing.M) {
	if suite, ok := os.LookupEnv(runSuiteHelper); ok {
		RunSuite(m, suite)
		return
	}
	os.Exit(m.Run())
}

// TestRunSuiteHelper is the body of the re-run suite; it does nothing otherwise.
func TestRunSuiteHelper(t *testing.T) {
	if os.Getenv(runSuiteHelper+"_FAIL") == "1" {
		t.Fatal("asked to fail")
	}
}

// runSuite re-runs this binary with RunSuite as its TestMain and returns the exit code.
func runSuite(t *testing.T, suite string, env map[string]string) (int, string) {
	t.Helper()
	cmd := exec.Command(os.Args[0], "-test.run=^TestRunSuiteHelper$")
	drop := []string{"CI_", "GITHUB_", "BUILD_", "GIT_", "TESTLOOKUP_"}
	for _, kv := range os.Environ() {
		keep := true
		for _, p := range drop {
			keep = keep && !strings.HasPrefix(kv, p)
		}
		if keep {
			cmd.Env = append(cmd.Env, kv)
		}
	}
	cmd.Env = append(cmd.Env, runSuiteHelper+"="+suite)
	for k, v := range env {
		cmd.Env = append(cmd.Env, k+"="+v)
	}
	out, err := cmd.CombinedOutput()
	if _, isExit := err.(*exec.ExitError); err != nil && !isExit {
		t.Fatalf("re-run: %v\n%s", err, out)
	}
	return cmd.ProcessState.ExitCode(), string(out)
}

func serverEnv(url string, extra map[string]string) map[string]string {
	env := map[string]string{
		"TESTLOOKUP_URL": url, "TESTLOOKUP_TOKEN": fakeToken, "TESTLOOKUP_PROJECT_ID": fakeProjectID,
	}
	for k, v := range extra {
		env[k] = v
	}
	return env
}

func sessionBody(t *testing.T, fs *fakeServer) map[string]interface{} {
	t.Helper()
	for _, r := range fs.recorded() {
		if r.Method == http.MethodPost && r.Path == "/api/v1/stream/sessions" {
			return r.Body
		}
	}
	t.Fatal("no session was created")
	return nil
}

func TestRunSuiteReportsUnderTheBuildNumberCINamed(t *testing.T) {
	t.Parallel()
	fs := newFakeServer(t)
	code, out := runSuite(t, "github.com/acme/shop/cart", serverEnv(fs.URL, map[string]string{
		"CI_BUILD_NUMBER": "4711", "GIT_BRANCH": "release/2", "GIT_COMMIT": "abc1234",
	}))
	if code != 0 {
		t.Fatalf("exit %d\n%s", code, out)
	}
	body := sessionBody(t, fs)
	for key, want := range map[string]string{"build_number": "4711", "branch": "release/2", "commit_hash": "abc1234"} {
		if body[key] != want {
			t.Errorf("%s = %v, want %q", key, body[key], want)
		}
	}
	last := fs.recorded()[len(fs.recorded())-1]
	if last.Method != http.MethodDelete {
		t.Errorf("last request was %s %s, want the session closed", last.Method, last.Path)
	}
}

func TestRunSuiteNamesABuildFromTheSuiteWhenCIDoesNot(t *testing.T) {
	for suite, prefix := range map[string]string{
		"github.com/acme/shop/cart": "shop/cart-",
		"cart":                      "go-test-",
		"":                          "go-test-",
	} {
		suite, prefix := suite, prefix
		t.Run(suite, func(t *testing.T) {
			t.Parallel()
			fs := newFakeServer(t)
			if code, out := runSuite(t, suite, serverEnv(fs.URL, nil)); code != 0 {
				t.Fatalf("exit %d\n%s", code, out)
			}
			if got := fmt.Sprint(sessionBody(t, fs)["build_number"]); !strings.HasPrefix(got, prefix) {
				t.Errorf("build_number = %q, want %q...", got, prefix)
			}
		})
	}
}

func TestRunSuiteKeepsTheTestsExitCode(t *testing.T) {
	fail := map[string]string{runSuiteHelper + "_FAIL": "1"}
	fs := newFakeServer(t)
	refusing := newFakeServer(t)
	refusing.deleteErr = http.StatusInternalServerError
	for name, tc := range map[string]struct {
		env  map[string]string
		code int
		says string
	}{
		"not configured, passing": {nil, 0, ""},
		"not configured, failing": {fail, 1, ""},
		"reported, failing":       {serverEnv(fs.URL, fail), 1, ""},
		"no server, passing":      {serverEnv("http://127.0.0.1:1", nil), 0, "running without reporting"},
		"no server, failing":      {serverEnv("http://127.0.0.1:1", fail), 1, "running without reporting"},
		"close refused, passing":  {serverEnv(refusing.URL, nil), 0, "failed to close session"},
	} {
		tc := tc
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			code, out := runSuite(t, "acme/cart", tc.env)
			if code != tc.code {
				t.Errorf("exit %d, want %d\n%s", code, tc.code, out)
			}
			if !strings.Contains(out, tc.says) {
				t.Errorf("output does not say %q\n%s", tc.says, out)
			}
		})
	}
}

// fakeTB is a test whose outcome the test sets; FailNow and SkipNow end the
// goroutine, as the real ones do.
type fakeTB struct {
	testing.TB
	failed, skipped bool
}

func (f *fakeTB) Helper()       {}
func (f *fakeTB) Failed() bool  { return f.failed }
func (f *fakeTB) Skipped() bool { return f.skipped }
func (f *fakeTB) FailNow()      { f.failed = true; runtime.Goexit() }
func (f *fakeTB) SkipNow()      { f.skipped = true; runtime.Goexit() }

func inGoroutine(fn func()) {
	done := make(chan struct{})
	go func() {
		defer close(done)
		defer func() { _ = recover() }()
		fn()
	}()
	<-done
}

func TestRunTestRecordsEveryOutcome(t *testing.T) {
	for name, tc := range map[string]struct {
		body func(*fakeTB)
		want string
	}{
		"passes":     {func(*fakeTB) {}, "PASSED"},
		"marks fail": {func(f *fakeTB) { f.failed = true }, "FAILED"},
		"fatal":      {func(f *fakeTB) { f.FailNow() }, "FAILED"},
		"skip":       {func(f *fakeTB) { f.SkipNow() }, "SKIPPED"},
		"panics":     {func(*fakeTB) { panic("boom") }, "FAILED"},
	} {
		s := bufferedSession()
		tb := &fakeTB{}
		inGoroutine(func() { NewTestReporter(s, "shop/cart").RunTest(tb, "TestPay", func() { tc.body(tb) }) })
		s.mu.Lock()
		n := len(s.buffer)
		s.mu.Unlock()
		if n != 1 {
			t.Errorf("%s: %d results recorded, want 1", name, n)
			continue
		}
		event := lastEvent(t, s)
		if event["status"] != tc.want || event["test_name"] != "TestPay" || event["suite_name"] != "shop/cart" {
			t.Errorf("%s: recorded %v, want %s for TestPay in shop/cart", name, event, tc.want)
		}
		if _, hasError := event["error_message"]; hasError != (tc.want == "FAILED") {
			t.Errorf("%s: error_message present = %v", name, hasError)
		}
	}
}

func TestTheWrappedTRecordsWhenDone(t *testing.T) {
	s := bufferedSession()
	qt := NewTestReporter(s, "shop").T(t)
	if len(s.buffer) != 0 {
		t.Fatal("recorded before Done")
	}
	qt.Done()
	if event := lastEvent(t, s); event["test_name"] != t.Name() || event["status"] != "PASSED" {
		t.Errorf("recorded %v", event)
	}
}

func TestLogAndMetricAreNotTestResults(t *testing.T) {
	s := bufferedSession()
	s.Log(context.Background(), "hello", "")
	event := lastEvent(t, s)
	meta, _ := event["metadata"].(map[string]interface{})
	if event["event_type"] != "log" || meta["message"] != "hello" || meta["level"] != "INFO" {
		t.Errorf("log event = %v", event)
	}
	s.Log(context.Background(), "bad", "ERROR")
	if meta, _ := lastEvent(t, s)["metadata"].(map[string]interface{}); meta["level"] != "ERROR" {
		t.Errorf("level = %v, want the caller's", meta["level"])
	}
	s.Metric(context.Background(), "heap", 12.75, "MB")
	event = lastEvent(t, s)
	meta, _ = event["metadata"].(map[string]interface{})
	if event["event_type"] != "metric" || meta["value"] != 12.75 || meta["unit"] != "MB" {
		t.Errorf("metric event = %v, want the unrounded value", event)
	}
}

func TestRecordBenchmarkReportsMilliseconds(t *testing.T) {
	s := bufferedSession()
	NewTestReporter(s, "shop").RecordBenchmark(&testing.B{}, "BenchmarkPay", time.Now().Add(-2*time.Second))
	event := lastEvent(t, s)
	meta, _ := event["metadata"].(map[string]interface{})
	value, _ := meta["value"].(float64)
	if meta["unit"] != "ms" || value < 2000 || value > 600000 {
		t.Errorf("metric = %v %v, want about 2000 ms", meta["value"], meta["unit"])
	}
}

func TestFlushClosesTheSessionAndOnlyWarnsWhenRefused(t *testing.T) {
	fs := newFakeServer(t)
	fs.deleteErr = http.StatusInternalServerError
	s, err := quietReporter(t, fs.URL).StartSession(context.Background(), SessionOptions{})
	if err != nil {
		t.Fatal(err)
	}
	tr := NewTestReporter(s, "shop")
	tr.RecordTest(&fakeTB{}, "TestPay", time.Now())
	tr.Flush(context.Background())
	if sent, failed := s.Stats(); sent != 1 || failed != 0 {
		t.Errorf("sent=%d failed=%d, want the buffered result sent", sent, failed)
	}
}

func TestClosingASessionTwiceClosesItOnce(t *testing.T) {
	fs := newFakeServer(t)
	s, err := quietReporter(t, fs.URL).StartSession(context.Background(), SessionOptions{})
	if err != nil {
		t.Fatal(err)
	}
	for i := 0; i < 2; i++ { // an explicit Close plus the deferred one
		if err := s.Close(context.Background()); err != nil {
			t.Fatalf("Close %d: %v", i+1, err)
		}
	}
	deletes := 0
	for _, r := range fs.recorded() {
		if r.Method == http.MethodDelete {
			deletes++
		}
	}
	if deletes != 1 {
		t.Errorf("%d session deletes, want 1", deletes)
	}
}

func TestCloseAcceptsAShortSessionID(t *testing.T) {
	fs := newFakeServer(t)
	s, err := quietReporter(t, fs.URL).StartSession(context.Background(), SessionOptions{})
	if err != nil {
		t.Fatal(err)
	}
	s.SessionID = "s1"
	if err := s.Close(context.Background()); err != nil {
		t.Fatal(err)
	}
}

func TestCallerPackageIsTheLastTwoFolders(t *testing.T) {
	if got := CallerPackage(); got != "go/testlookup" {
		t.Errorf("CallerPackage() = %q", got)
	}
}
