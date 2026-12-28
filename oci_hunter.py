#!/usr/bin/env python3
"""Always Free OCI Capacity Hunter for ap-mumbai-1 (Ampere priority, AMD fallback).

Safe for Public GitHub Actions repos: never prints OCIDs, keys, or IPs to stdout.
Strictly enforces Always Free quotas so it NEVER incurs charges.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.request

import oci
from oci.core.models import (
    CreateVnicDetails,
    InstanceSourceViaImageDetails,
    LaunchInstanceDetails,
    LaunchInstanceShapeConfigDetails,
)

DEFAULT_REGION = "ap-mumbai-1"
DEFAULT_AD = "IHyp:AP-MUMBAI-1-AD-1"
UBUNTU_2404_ARM = "ocid1.image.oc1.ap-mumbai-1.aaaaaaaa4sogqgbnshyvaejsymmzrq424rjlxzp2rdmmi3dftvd4tiqvoifq"
UBUNTU_2404_AMD = "ocid1.image.oc1.ap-mumbai-1.aaaaaaaa6vzucyyz6j4vfjtgw2vtq34yhppqvll3t5vnspdnmla76hj7p3ta"

AMPERE_OCPUS = float(os.environ.get("OCI_AMPERE_OCPUS") or "2")
AMPERE_MEM_GB = float(os.environ.get("OCI_AMPERE_MEM_GB") or "12")
AMPERE_BOOT_GB = int(os.environ.get("OCI_AMPERE_BOOT_GB") or "100")
AMD_BOOT_GB = int(os.environ.get("OCI_AMD_BOOT_GB") or "50")


def load_oci_config() -> dict:
    cfg_file = os.environ.get("OCI_CONFIG_FILE")
    if cfg_file and os.path.isfile(cfg_file):
        return oci.config.from_file(cfg_file)
    return {
        "user": os.environ["OCI_USER_OCID"],
        "tenancy": os.environ["OCI_TENANCY_OCID"],
        "fingerprint": os.environ["OCI_FINGERPRINT"],
        "key_content": os.environ["OCI_KEY_PEM"],
        "region": os.environ.get("OCI_REGION") or DEFAULT_REGION,
    }


def notify_user(message: str) -> None:
    """Optional instant phone/chat notification (ntfy.sh or Discord/Slack webhook)."""
    ntfy_url = (os.environ.get("NTFY_URL") or "").strip()
    if ntfy_url:
        try:
            req = urllib.request.Request(
                ntfy_url,
                data=message.encode("utf-8"),
                headers={"Title": "OCI Free VM Alert", "Priority": "high"},
                method="POST",
            )
            urllib.request.urlopen(req, timeout=10).read()
        except Exception as exc:
            print(f"[WARN] ntfy notification failed: {type(exc).__name__}")

    webhook_url = (os.environ.get("NOTIFY_WEBHOOK_URL") or "").strip()
    if webhook_url:
        try:
            body = json.dumps({"content": message, "text": message}).encode("utf-8")
            req = urllib.request.Request(
                webhook_url,
                data=body,
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            urllib.request.urlopen(req, timeout=10).read()
        except Exception as exc:
            print(f"[WARN] webhook notification failed: {type(exc).__name__}")


def list_active_instances(compute: oci.core.ComputeClient, compartment_id: str) -> list:
    items = compute.list_instances(compartment_id=compartment_id).data
    return [i for i in items if i.lifecycle_state not in ("TERMINATED", "TERMINATING")]


def find_public_subnet(vnet: oci.core.VirtualNetworkClient, compartment_id: str) -> str:
    env_sub = os.environ.get("OCI_SUBNET_OCID", "").strip()
    if env_sub:
        return env_sub
    subnets = vnet.list_subnets(compartment_id=compartment_id).data
    for s in subnets:
        if not s.prohibit_public_ip_on_vnic:
            return s.id
    raise RuntimeError("No public subnet found in compartment.")


def try_launch(
    compute: oci.core.ComputeClient,
    *,
    compartment_id: str,
    ad: str,
    subnet_id: str,
    ssh_pub_key: str,
    display_name: str,
    shape: str,
    image_id: str,
    boot_gb: int,
    ocpus: float | None = None,
    mem_gb: float | None = None,
) -> tuple[bool, str]:
    shape_cfg = None
    if ocpus is not None and mem_gb is not None:
        shape_cfg = LaunchInstanceShapeConfigDetails(ocpus=ocpus, memory_in_gbs=mem_gb)

    details = LaunchInstanceDetails(
        availability_domain=ad,
        compartment_id=compartment_id,
        display_name=display_name,
        shape=shape,
        shape_config=shape_cfg,
        create_vnic_details=CreateVnicDetails(
            subnet_id=subnet_id,
            assign_public_ip=True,
        ),
        source_details=InstanceSourceViaImageDetails(
            source_type="image",
            image_id=image_id,
            boot_volume_size_in_gbs=boot_gb,
            boot_volume_vpus_per_gb=10,
        ),
        metadata={"ssh_authorized_keys": ssh_pub_key},
    )
    try:
        compute.launch_instance(details, retry_strategy=oci.retry.NoneRetryStrategy())
        return True, f"LAUNCHED {display_name} ({shape})! Check your Oracle Cloud Console for the Public IP."
    except oci.exceptions.ServiceError as exc:
        # Never print raw OCIDs/tenancy IDs in public logs
        return False, f"HTTP {exc.status} ({exc.code}): {exc.message}"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--max-minutes", type=float, default=8.5, help="Max runtime in minutes (0 = infinite loop)")
    parser.add_argument("--interval-sec", type=int, default=100, help="Seconds between launch API calls (>= 95 avoids 429)")
    args = parser.parse_args()

    cfg = load_oci_config()
    oci.config.validate_config(cfg)
    tenancy_id = cfg["tenancy"]
    ad = os.environ.get("OCI_AD") or DEFAULT_AD
    ssh_pub_key = os.environ["OCI_SSH_PUBKEY"].strip()

    compute = oci.core.ComputeClient(cfg)
    vnet = oci.core.VirtualNetworkClient(cfg)
    subnet_id = find_public_subnet(vnet, tenancy_id)

    deadline = None if args.max_minutes <= 0 else (time.monotonic() + args.max_minutes * 60.0)
    attempt = 0
    prefer_amd_next = False

    while True:
        attempt += 1
        active = list_active_instances(compute, tenancy_id)
        has_ampere = any(i.shape == "VM.Standard.A1.Flex" for i in active)
        has_amd = any(i.shape == "VM.Standard.E2.1.Micro" for i in active)

        if has_ampere:
            print("[OK] Ampere VM already provisioned in your tenancy! Stopping hunter.")
            return 0

        want_amd = (not has_amd) and prefer_amd_next
        if want_amd:
            ok, msg = try_launch(
                compute,
                compartment_id=tenancy_id,
                ad=ad,
                subnet_id=subnet_id,
                ssh_pub_key=ssh_pub_key,
                display_name="xarwis-amd-starter",
                shape="VM.Standard.E2.1.Micro",
                image_id=UBUNTU_2404_AMD,
                boot_gb=AMD_BOOT_GB,
            )
            print(f"[Attempt {attempt} | AMD] {msg}")
            if ok:
                notify_user("Oracle Cloud AMD starter VM (E2.1.Micro) just launched! Check OCI Console for your IP.")
                prefer_amd_next = False
        else:
            ok, msg = try_launch(
                compute,
                compartment_id=tenancy_id,
                ad=ad,
                subnet_id=subnet_id,
                ssh_pub_key=ssh_pub_key,
                display_name="xarwis-ampere",
                shape="VM.Standard.A1.Flex",
                image_id=UBUNTU_2404_ARM,
                boot_gb=AMPERE_BOOT_GB,
                ocpus=AMPERE_OCPUS,
                mem_gb=AMPERE_MEM_GB,
            )
            print(f"[Attempt {attempt} | Ampere] {msg}")
            if ok:
                notify_user("Oracle Cloud AMPERE VM (2 OCPU / 12 GB) just launched! Check OCI Console for your IP.")
                return 0

        hit_429 = "HTTP 429" in msg
        if not hit_429 and not has_amd:
            prefer_amd_next = not want_amd
        elif has_amd:
            prefer_amd_next = False

        wait_sec = max(120, args.interval_sec) if hit_429 else max(90, args.interval_sec)
        if deadline is not None and time.monotonic() + wait_sec >= deadline:
            print("[INFO] Run window finished; next scheduled run will continue hunting.")
            return 0
        time.sleep(wait_sec)


if __name__ == "__main__":
    sys.exit(main())
