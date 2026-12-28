# OCI Always Free Capacity Hunter

Standalone public-repo GitHub Actions hunter for Oracle Cloud Always Free (`ap-mumbai-1`).
Keeping this in a separate **Public** repo gives you **unlimited free GitHub Actions minutes** without touching your private repos' 2,000-minute quota.

## Security
- Never trigger on `pull_request` (only `schedule` and `workflow_dispatch`).
- Never commit `.pem` keys or OCIDs—store them strictly in **Repository Secrets**.
- `oci_hunter.py` scrubs OCIDs and IPs from stdout logs.

## Setup
1. Create a **Public** repo on GitHub (e.g. `Noetic50/oci-free-hunter`).
2. Push this folder to that repo.
3. Add **Settings -> Secrets and variables -> Actions**:
   - `OCI_USER_OCID`
   - `OCI_TENANCY_OCID`
   - `OCI_FINGERPRINT`
   - `OCI_KEY_PEM`
   - `OCI_SSH_PUBKEY`
   - `OCI_SUBNET_OCID`
   - *(Optional phone alert)* `NTFY_URL` (e.g. `https://ntfy.sh/your-secret-topic-name`) or `NOTIFY_WEBHOOK_URL` (Discord/Slack webhook)
4. Click **Actions -> OCI Always Free Hunter -> Run workflow**.
