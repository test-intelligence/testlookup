package testlookup

import (
	"context"
	"testing"
	"time"
)

// Issue 641: the README's TestMain leaves its *TestReporter nil when no server is
// configured, and the first test that used it panicked.
func TestReporterDoesNothingWhenReportingIsOff(t *testing.T) {
	for name, tr := range map[string]*TestReporter{
		"nil reporter": nil,
		"no session":   NewTestReporter(nil, "pkg/cart"),
	} {
		t.Run(name, func(t *testing.T) {
			tr.RecordTest(t, "TestCart", time.Now())
			tr.RecordBenchmark(&testing.B{}, "BenchmarkCart", time.Now())
			tr.T(t).Done()
			tr.Flush(context.Background())

			ran := false
			tr.RunTest(t, "TestCart", func() { ran = true })
			if !ran {
				t.Fatal("RunTest did not run its function")
			}
		})
	}
}
