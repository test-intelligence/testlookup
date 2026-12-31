"""Report commands — pdf, share."""
import asyncio
from pathlib import Path
from typing import Optional

import typer

from testlookup_cli import client, options, output
from testlookup_cli.errors import exit_code_for

reports_app = typer.Typer(name="reports", help="Export and share reports")

#: The report layouts the server makes.
LAYOUTS = ("executive", "engineering")


@reports_app.command("pdf", epilog=options.examples(
    "testlookup reports pdf <run-id>",
    "testlookup reports pdf <run-id> --out-file run-42.pdf --layout engineering",
))
def pdf(
    run_id: str = typer.Argument(..., help="Run ID"),
    out_file: Optional[Path] = options.out_file("Where to write the PDF. Default: report.pdf."),
    layout: str = options.choice_option("executive", "--layout", values=LAYOUTS, canonical=True, help="Which report to make."),
    profile_name: str = options.profile(),
    output_format: str = options.output(file_alias=True),
    as_json: bool = options.json_flag(),
    legacy_out: Optional[Path] = options.out_alias(),
):
    """Download a PDF report for a run."""
    out, output_format = options.resolve_out_file(
        out_file, output_format, as_json, legacy_out=legacy_out, default=Path("report.pdf"),
    )
    try:
        data = asyncio.run(client.download(f"/api/v1/reports/runs/{run_id}/pdf", params={"layout": layout}, profile_name=profile_name))
        out.write_bytes(data)
        if output_format in options.STRUCTURED:
            output.print_structured({"file": str(out), "bytes": len(data), "run_id": run_id, "layout": layout}, output_format)
            return
        output.print_success(f"Report saved to {out} ({len(data):,} bytes)")
    except Exception as e:
        output.print_error(str(e))
        raise typer.Exit(exit_code_for(e))


@reports_app.command("share", epilog=options.examples(
    "testlookup reports share <run-id>",
    "testlookup reports share <run-id> --expires 14 --layout engineering -o json",
))
def share(
    run_id: str = typer.Argument(..., help="Run ID"),
    expires_days: int = typer.Option(7, "--expires", help="Expiry in days (1-30)"),
    layout: str = options.choice_option("executive", "--layout", values=LAYOUTS, canonical=True, help="Which report the link opens."),
    profile_name: str = options.profile(),
    output_format: str = options.output(),
    as_json: bool = options.json_flag(),
):
    """Create a time-limited share link for a run report."""
    output_format = options.resolve_output(output_format, as_json)
    try:
        data = asyncio.run(client.request(
            "POST", f"/api/v1/reports/runs/{run_id}/share",
            json_body={"expiry_days": expires_days, "layout": layout},
            profile_name=profile_name,
        ))
        output.render(data, output_format)
    except Exception as e:
        output.print_error(str(e))
        raise typer.Exit(exit_code_for(e))
