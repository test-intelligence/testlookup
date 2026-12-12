#!/usr/bin/env python3
"""Validate AWS ALB subnet CIDRs and add their narrow NetworkPolicy rules.

The checked-in aws-eks overlay deliberately contains no address-range ingress
rules.  ``deploy-k8s.sh`` uses this helper on a temporary overlay so an AWS
render can admit only the operator-supplied ALB subnets, on only the three pod
ports targeted by the ALB.
"""

from __future__ import annotations

import argparse
import ipaddress
import re
import sys
from pathlib import Path


ALB_TARGETS = (
    ("allow-frontend", 8080),
    ("allow-backend", 8000),
    ("allow-mcp", 8002),
)
GENERATED_MARKER = "  # Generated ALB subnet rules; do not add these to the checked-in overlay."


def validate_cidrs(raw: str) -> tuple[str, ...]:
    """Return canonical AWS subnet CIDRs, rejecting unsafe inputs."""

    values = [value.strip() for value in raw.split(",")]
    if not values or any(not value for value in values):
        raise ValueError("--alb-subnet-cidrs requires a comma-separated list without empty entries")

    networks: list[ipaddress.IPv4Network | ipaddress.IPv6Network] = []
    for value in values:
        try:
            network = ipaddress.ip_network(value, strict=True)
        except ValueError as exc:
            raise ValueError(f"invalid ALB subnet CIDR {value!r}: {exc}") from exc
        prefix = value.rpartition("/")
        if not prefix[1] or not re.fullmatch(r"[0-9]+", prefix[2]):
            raise ValueError(
                f"ALB subnet CIDR {value!r} must use explicit prefix notation"
            )
        if network in networks:
            raise ValueError(f"duplicate ALB subnet CIDR {network}")
        networks.append(network)

    # Check the complete set as well as individual entries.  Two /1 values,
    # for example, are another spelling of an unrestricted /0 source.
    for version in (4, 6):
        same_family = [network for network in networks if network.version == version]
        collapsed = tuple(ipaddress.collapse_addresses(same_family))
        if any(network.prefixlen == 0 for network in collapsed):
            family = "IPv4" if version == 4 else "IPv6"
            raise ValueError(f"ALB subnet CIDRs must not allow unrestricted {family} sources")

    # AWS VPC accepts IPv4 subnet prefixes from /16 through /28. IPv6 subnet
    # prefixes may be /44 through /64, but only at four-bit boundaries. Do not
    # restrict address ownership: public BYOIP subnet CIDRs are valid inputs.
    for network in networks:
        if network.version == 4 and not 16 <= network.prefixlen <= 28:
            raise ValueError(
                f"AWS IPv4 subnet CIDR {network} must use a prefix length "
                "from /16 through /28"
            )
        if network.version == 6 and (
            not 44 <= network.prefixlen <= 64 or network.prefixlen % 4 != 0
        ):
            raise ValueError(
                f"AWS IPv6 subnet CIDR {network} must use a prefix length "
                "from /44 through /64 in /4 increments"
            )

    return tuple(str(network) for network in networks)


def _generated_patches(cidrs: tuple[str, ...]) -> str:
    peers = "\n".join(
        f"            - ipBlock:\n                cidr: {cidr}" for cidr in cidrs
    )
    patches = [GENERATED_MARKER]
    for policy, port in ALB_TARGETS:
        patches.append(
            "  - patch: |-\n"
            "      - op: add\n"
            "        path: /spec/ingress/-\n"
            "        value:\n"
            "          from:\n"
            f"{peers}\n"
            "          ports:\n"
            "            - protocol: TCP\n"
            f"              port: {port}\n"
            "    target:\n"
            "      kind: NetworkPolicy\n"
            f"      name: {policy}"
        )
    return "\n".join(patches) + "\n\n"


def configure_overlay(kustomization: Path, cidrs: tuple[str, ...]) -> None:
    """Insert generated rules into a temporary aws-eks kustomization."""

    text = kustomization.read_text(encoding="utf-8")
    if GENERATED_MARKER in text:
        raise ValueError(f"{kustomization} already contains generated ALB subnet rules")

    images = tuple(re.finditer(r"^images:\s*$", text, flags=re.MULTILINE))
    if len(images) != 1 or not re.search(r"^patches:\s*$", text, flags=re.MULTILINE):
        raise ValueError(f"{kustomization} is not the expected aws-eks kustomization")

    insertion = images[0].start()
    configured = text[:insertion] + _generated_patches(cidrs) + text[insertion:]
    kustomization.write_text(configured, encoding="utf-8", newline="\n")


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cidrs", required=True, help="comma-separated ALB subnet CIDRs")
    parser.add_argument(
        "--kustomization",
        type=Path,
        help="temporary aws-eks kustomization to update; omit to validate only",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        cidrs = validate_cidrs(args.cidrs)
        if args.kustomization is not None:
            configure_overlay(args.kustomization, cidrs)
        else:
            print(",".join(cidrs))
    except (OSError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
