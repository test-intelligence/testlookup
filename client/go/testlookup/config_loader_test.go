package testlookup

import (
	"os"
	"path/filepath"
	"testing"
)

var configVars = []string{
	"TESTLOOKUP_URL", "TESTLOOKUP_ENDPOINT", "TESTLOOKUP_API_KEY", "TESTLOOKUP_TOKEN", "TESTLOOKUP_PROJECT_ID",
	"TESTLOOKUP_PROJECT", "TESTLOOKUP_LAUNCH", "TESTLOOKUP_SUITE", "TESTLOOKUP_RELEASE", "TESTLOOKUP_BUILD",
	"TESTLOOKUP_BRANCH", "TESTLOOKUP_COMMIT", "TESTLOOKUP_FRAMEWORK",
}

// inEmptyDirs moves the test to an empty working directory and an empty home.
func inEmptyDirs(t *testing.T) (work, home string) {
	t.Helper()
	for _, name := range configVars {
		t.Setenv(name, "")
	}
	was, err := os.Getwd()
	if err != nil {
		t.Fatal(err)
	}
	work, home = t.TempDir(), t.TempDir()
	t.Setenv("HOME", home)
	t.Setenv("USERPROFILE", home)
	if err := os.Chdir(work); err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { _ = os.Chdir(was) })
	return work, home
}

func writeProperties(t *testing.T, dir, text string) {
	t.Helper()
	if err := os.MkdirAll(dir, 0o755); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(filepath.Join(dir, "testlookup.properties"), []byte(text), 0o600); err != nil {
		t.Fatal(err)
	}
}

func TestLoadConfigReadsEveryPropertiesKey(t *testing.T) {
	work, _ := inEmptyDirs(t)
	writeProperties(t, work, "# comment\n! comment\n\nnot a pair\ntestlookup.unknown=x\n"+
		"testlookup.endpoint = http://lookup.example.test:8000/a=b\ntestlookup.api.key: key-test-only\ntestlookup.token=tok-test-only\n"+
		"testlookup.project=proj\ntestlookup.launch=launch\ntestlookup.suite=suite\ntestlookup.release=2.1\n"+
		"testlookup.build=77\ntestlookup.branch=main\ntestlookup.commit=abc\ntestlookup.framework=ginkgo\ntestlookup.branch=\n")
	want := ResolvedConfig{
		BaseURL: "http://lookup.example.test:8000/a=b", APIKey: "key-test-only", Token: "tok-test-only", ProjectID: "proj",
		LaunchName: "launch", SuiteName: "suite", ReleaseName: "2.1", BuildNumber: "77", Branch: "main",
		CommitHash: "abc", Framework: "ginkgo",
	}
	if got := LoadConfig(); got != want {
		t.Errorf("LoadConfig() = %+v\nwant %+v", got, want)
	}
}

func TestTheEnvironmentBeatsThePropertiesFile(t *testing.T) {
	work, _ := inEmptyDirs(t)
	writeProperties(t, work, "testlookup.url=http://file.example.test\ntestlookup.branch=from-file\n")
	t.Setenv("TESTLOOKUP_URL", "http://env.example.test")
	if got := LoadConfig(); got.BaseURL != "http://env.example.test" || got.Branch != "from-file" {
		t.Errorf("LoadConfig() = %+v", got)
	}
	t.Setenv("TESTLOOKUP_ENDPOINT", "http://endpoint.example.test")
	if got := LoadConfig(); got.BaseURL != "http://endpoint.example.test" {
		t.Errorf("BaseURL = %q, want TESTLOOKUP_ENDPOINT", got.BaseURL)
	}
}

func TestTheNearestPropertiesFileWins(t *testing.T) {
	work, home := inEmptyDirs(t)
	if got := LoadConfig(); got != (ResolvedConfig{}) {
		t.Errorf("with no file: %+v", got)
	}
	// Farthest first: each file added is nearer and must take over.
	for _, dir := range []string{filepath.Join(home, ".testlookup"), filepath.Join(work, ".testlookup"), work} {
		writeProperties(t, dir, "testlookup.build="+filepath.ToSlash(dir))
		if got := LoadConfig().BuildNumber; got != filepath.ToSlash(dir) {
			t.Errorf("BuildNumber = %q, want the file in %q", got, dir)
		}
	}
}

func TestAFolderNamedLikeTheFileIsIgnored(t *testing.T) {
	work, _ := inEmptyDirs(t)
	if err := os.Mkdir(filepath.Join(work, "testlookup.properties"), 0o755); err != nil {
		t.Fatal(err)
	}
	if got := LoadConfig(); got != (ResolvedConfig{}) {
		t.Errorf("LoadConfig() = %+v", got)
	}
}
