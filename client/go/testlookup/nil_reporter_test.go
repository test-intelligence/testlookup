package testlookup

import (
	"context"
	"testing"
	"time"
)

// When TestLookup is not configured, the README's TestMain never creates a
// reporter, so every test calls its helpers on a nil *TestReporter. Those
// calls must do nothing instead of panicking, and RunTest must still run the
// test body.

func exerciseReporterWithReportingOff(t *testing.T, tr *TestReporter) {
	t.Helper()

	tr.RecordTest(t, "TestLogin", time.Now())

	ran := false
	tr.RunTest(t, "TestTable", func() { ran = true })
	if !ran {
		t.Fatal("RunTest did not run its function")
	}

	qt := tr.T(t)
	qt.Done()

	result := testing.Benchmark(func(b *testing.B) {
		tr.RecordBenchmark(b, "BenchmarkLogin", time.Now())
	})
	if result.N == 0 {
		t.Fatal("the benchmark calling RecordBenchmark did not complete")
	}

	tr.Flush(context.Background())
}

func TestNilTestReporterIsANoOp(t *testing.T) {
	var tr *TestReporter
	exerciseReporterWithReportingOff(t, tr)
}

func TestTestReporterWithoutASessionIsANoOp(t *testing.T) {
	exerciseReporterWithReportingOff(t, NewTestReporter(nil, "pkg/cart"))
}
