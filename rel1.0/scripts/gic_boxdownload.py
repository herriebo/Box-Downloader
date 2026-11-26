from __future__ import annotations

import json
import os
import re
import sys
import time
from urllib.parse import urlparse

from pathlib import Path

import requests

BOX_API = "https://api.box.com"
BOX_API_VERSION = f"{BOX_API}/2.0"

BOX_CLIENT_ID = os.environ["BOX_CLIENT_ID"]
BOX_CLIENT_SECRET = os.environ["BOX_CLIENT_SECRET"]
BOX_ENTERPRISE_ID = os.environ["BOX_ENTERPRISE_ID"]
RL_ACCESS_TOKEN = os.environ["RL_ACCESS_TOKEN"]
FOLDER_ID = os.environ["BOX_FOLDER_ID"]
RL_ACCESS_TOKEN = os.environ["RL_ACCESS_TOKEN"]
JF_ACCESS_TOKEN = os.environ.get("JF_ACCESS_TOKEN")
DOWNLOAD_DIR = Path(os.environ.get("DOWNLOAD_DIR", "downloads"))

# RL_BASE_URL = os.environ["RL_BASE_URL"]
RL_BASE_URL = "https://a1000-4nch0r01.reversinglabs.com"
RL_HEADERS = {"Authorization": f"Token {RL_ACCESS_TOKEN}"}

JF_BASE_URL = "https://trialt6u9my.jfrog.io/artifactory"
JF_REPOSITORY = "BoxDownloads"

JF_HEADERS = {
    "Authorization": f"Bearer {JF_ACCESS_TOKEN}"
}

    
# Dynamic analysis sandbox settings.
# Platform options: windows7, windows10, windows11, macos_11, linux
DYNAMIC_PLATFORM = "windows10"
DYNAMIC_TIMEOUT = 200
DYNAMIC_INTERNET_SIMULATION = True

# How long to wait between status-poll attempts (seconds).
POLL_INTERVAL = 15


class BoxDownloader:
    def __init__(self, client_id, client_secret, enterprise_id):
        self.client_id = client_id
        self.client_secret = client_secret
        self.enterprise_id = enterprise_id
        self.access_token = None
        self.token_fetched_at = 0
        
    def ensure_valid_token(self):
        """Refreshes the token if it doesn't exist or is older than 50 minutes"""
        current_time = time.time()
        # 3000 seconds = 50 minutes (buffer room before the 60-minute hard limit)
        if not self.access_token or (current_time - self.token_fetched_at) > 3000:
            print("Token expired or nearing expiration. Fetching a new one...")
            
            url = "https://api.box.com/oauth2/token"
            payload = {
                "grant_type": "client_credentials",
                "client_id": self.client_id,
                "client_secret": self.client_secret,
                "box_subject_type": "enterprise",
                "box_subject_id": self.enterprise_id
            }
            headers = {"Content-Type": "application/x-www-form-urlencoded"}
            
            response = requests.post(url, data=payload, headers=headers)
            if response.status_code != 200:
                print(f"Auth failed: {response.text}")
                sys.exit(1)
                
            self.access_token = response.json()["access_token"]
            self.token_fetched_at = time.time()

    def download_file(self, file_id, destination_path):
        """Downloads a single file safely by validating the token first"""
        # 1. Make sure we have a fresh token BEFORE starting this individual download
        self.ensure_valid_token()
        
        url = f"{BOX_API_VERSION}/files/{file_id}/content"
        headers = {
            "Authorization": f"Bearer {self.access_token}",
        }

        # 2. Use stream=True so large files don't overwhelm your GitHub runner's memory
        print(f"Requesting download link for File ID: {file_id}...")
        response = requests.get(url, headers=headers, stream=True)
        
        if response.status_code != 200:
            print(f"Download request failed: {response.text}")
            return False
            
        # 3. Stream the chunks to a local file
        print(f"Streaming data to {destination_path}...")
        with open(destination_path, 'wb') as f:
            for chunk in response.iter_content(chunk_size=8192):
                if chunk:
                    f.write(chunk)
        print("Download complete!")
        return True

    def list_folder_items(self, folder_id="0"):
        """Lists all files and subfolders within a specific Box folder ID"""

        files = []
        offset = 0
        limit = 1000

        # Ensure we have a valid token before making the API call
        self.ensure_valid_token()
        
        # Target endpoint for folder items
        url = f"{BOX_API_VERSION}/folders/{folder_id}/items"
        headers = {
            "Authorization": f"Bearer {self.access_token}",
        }
        
        while True:
            response = requests.get(
                f"{url}",
                headers=headers,
                params={
                    "limit": limit,
                    "offset": offset,
                    "fields": "id,name,type,size,etag",
                },
                timeout=30,
            )

            response.raise_for_status()

            data = response.json()
            entries = data.get("entries", [])

            for item in entries:
                print(f"Processing item: {item}")
                if item.get("type") == "file":
                    files.append(item)

            if len(entries) < limit:
                break

            offset += limit

        return files

    def delete_file(self, file_info):
        """
        Delete the file from Box.

        Box may move the file to Trash depending on account/enterprise settings.
        """
    
        file_id = file_info["id"]
        file_name = file_info["name"]
        headers = {
            "Authorization": f"Bearer {self.access_token}",
        }

        print(f"Deleting from Box: {file_name}")

        response = requests.delete(
            f"{BOX_API_VERSION}/files/{file_id}",
            headers=headers,
            timeout=30,
        )

        response.raise_for_status()

        print(f"  Deleted from Box: {file_name}")


    def move_file(self, file_info, dest_folder):
        """
        Move the file to a different folder in Box.

        This function moves the file to the folder corresponding to the folder ID passed in "dest_folder".
        """
    
        file_id = file_info["id"]
        file_name = file_info["name"]
        headers = {
            "Authorization": f"Bearer {self.access_token}",
        }

        print(f"Moving file to a different folder: {file_name}")

        response = requests.put(
            f"{BOX_API_VERSION}/files/{file_id}",
            payload = {
                "parent": {
                    "id": dest_folder
                }
            },
            headers=headers,
            timeout=30,
        )

        response.raise_for_status()

        print(f"Successfully moved '{file_name}' to folder ID: {dest_folder}")


def download_file(file_info, box_downloader):
    """
    Download one Box file to the local runner.

    Returns the local Path after a successful download.
    """
    file_id = file_info["id"]
    file_name = file_info["name"]
    expected_size = int(file_info.get("size", 0))

    DOWNLOAD_DIR.mkdir(parents=True, exist_ok=True)

    destination = DOWNLOAD_DIR / file_name
    temporary = DOWNLOAD_DIR / f".{file_name}.part"

    print(f"Downloading: {file_name}")
    print(f"  Box file ID: {file_id}")
    print(f"  Expected size: {expected_size} bytes")

    # Remove an incomplete file from a previous failed run.
    if temporary.exists():
        temporary.unlink()

    url = f"{BOX_API}/files/{file_id}/content"

    box_downloader.download_file(file_id, temporary)

    if destination.exists():
        destination.unlink()

    temporary.rename(destination)

    print(f"  Download successful: {destination}")

    return destination, url, file_name


def submit_file(local_path: str, filename: str) -> str:
    """Submit the file for static + dynamic analysis. Returns the SHA1 hash."""
    print(f"\nSubmitting '{filename}' to Spectra Analyze...")

    # The analysis object triggers ReversingLabs Cloud Sandbox (dynamic analysis)
    # in addition to the default static analysis that runs on every submission.
    # https://docs.reversinglabs.com/SpectraAnalyze/API%20Documentation/submissions/
    analysis_config = {
        "rl_dynamic_analysis": {
            "platform": DYNAMIC_PLATFORM,
            "timeout": DYNAMIC_TIMEOUT,
            "internet_simulation": DYNAMIC_INTERNET_SIMULATION,
        }
    }

    with open(local_path, "rb") as f:
        response = requests.post(
            f"{RL_BASE_URL}/api/submit/file/",
            headers=RL_HEADERS,
            files={"file": (filename, f)},
            data={"analysis": json.dumps(analysis_config)},
        )
    response.raise_for_status()

    sha1 = response.json()["detail"]["sha1"]
    print(f"  Submitted. SHA1: {sha1}")
    return sha1


def poll_until_processed(sha1: str) -> None:
    """Block until Spectra Analyze reports the sample as processed (static analysis done)."""
    print(f"\nPolling for static analysis completion (checking every {POLL_INTERVAL}s)...")

    # https://docs.reversinglabs.com/SpectraAnalyze/API%20Documentation/processing/
    while True:
        response = requests.post(
            f"{RL_BASE_URL}/api/samples/status/",
            headers=RL_HEADERS,
            json={"hash_values": [sha1]},
        )
        response.raise_for_status()

        status = response.json()["results"][0]["status"]
        if status == "processed":
            print("  Static analysis complete.")
            return

        print(f"  Status: {status} — waiting {POLL_INTERVAL}s...")
        time.sleep(POLL_INTERVAL)


def poll_until_dynamic_analysis_complete(sha1: str) -> None:
    """Block until the RL Cloud Sandbox (dynamic analysis) has finished running."""
    print(f"\nPolling for dynamic analysis completion (checking every {POLL_INTERVAL}s)...")

    # The Summary Report API exposes the rl_cloud_sandbox block, which includes a
    # "status" field that is "Processing" while the sandbox is still running, and
    # "Reanalyzing" when a previously-analyzed sample is being re-detonated. Both
    # are non-terminal — wait until it transitions to something else (e.g. "Done").
    # https://docs.reversinglabs.com/SpectraAnalyze/API%20Documentation/report-summary-api/
    in_progress_statuses = {"Processing", "Reanalyzing"}
    while True:
        response = requests.post(
            f"{RL_BASE_URL}/api/samples/v2/list/",
            headers=RL_HEADERS,
            json={"hash_values": [sha1], "fields": ["rl_cloud_sandbox"]},
        )
        response.raise_for_status()

        sandbox = response.json()["results"][0].get("rl_cloud_sandbox", {})
        status = sandbox.get("status", "Unknown")

        if status not in in_progress_statuses:
            print(f"  Dynamic analysis complete (status: {status}).")
            return

        print(f"  Sandbox status: {status} — waiting {POLL_INTERVAL}s...")
        time.sleep(POLL_INTERVAL)


def get_classification(sha1: str) -> tuple[str, int, str]:
    """Return (classification, risk_score, threat_name) for the sample."""

    # https://docs.reversinglabs.com/SpectraAnalyze/API%20Documentation/classification-status-api/
    response = requests.get(
        f"{RL_BASE_URL}/api/samples/v3/{sha1}/classification/",
        headers=RL_HEADERS,
    )
    response.raise_for_status()

    result = response.json()
    classification = result.get("classification", "unknown").lower()
    risk_score = result.get("riskscore", 0)
    threat_name = result.get("classification_result", "N/A")
    return classification, risk_score, threat_name
    

def upload_to_jfrog(local_file_path, repo_path):
    if not JF_BASE_URL or not JF_ACCESS_TOKEN:
        raise ValueError("Missing JFrog environment variables.")

    # Construct the full Artifactory REST API endpoint
    # Target format: https://<domain>.jfrog.io/artifactory/<repo-name>/<path>/<filename>
    filename = os.path.basename(local_file_path)
    upload_url = f"{JF_BASE_URL}/{JF_REPOSITORY}/{local_file_path}"

    print(f"Uploading {local_file_path} to {upload_url}...")

    # Open the file in binary mode and PUT it to Artifactory
    with open(local_file_path, "rb") as file_data:
        response = requests.put(upload_url, headers=JF_HEADERS, data=file_data)

    if response.status_code in (200, 201, 202):
        print("Upload successful!")
        print(response.json())
    else:
        print(f"Upload failed with status code: {response.status_code}")
        print(response.text)
        response.raise_for_status()


def process_file(file_info, box_downloader):
    """
    Download first, then delete from Box.

    If download fails, the Box file is NOT deleted.
    """
    file_name = file_info["name"]

    try:
        local_file, url, filename = download_file(file_info, box_downloader)

        # Only reach this point after successful download
        # and size verification.
        # delete_box_file(file_info)
        box_downloader.delete_file(file_info)

        # Step 2: Submit for static + dynamic analysis
        sha1 = submit_file(local_file, filename)
        print(f"  Traceability — SHA1: {sha1}")

        # Step 3: Wait for the sample to be registered and statically analyzed
        poll_until_processed(sha1)

        # Step 4: Wait for the dynamic sandbox detonation to finish
        poll_until_dynamic_analysis_complete(sha1)

        # Step 5: Retrieve the verdict
        classification, risk_score, threat_name = get_classification(sha1)

        print("\n--- Verdict ---")
        print(f"  Source URL:     {url}")
        print(f"  Local file:     {local_file}")
        print(f"  SHA1:           {sha1}")
        print(f"  Classification: {classification.upper()}")
        print(f"  Risk Score:     {risk_score}/10")
        print(f"  Threat Name:    {threat_name}")


        print(f"SUCCESS: {file_name}")

        # Step 6: Gate — mirror the scan_artifact.py MALICIOUS/SUSPICIOUS → fail logic
        if classification in ("malicious", "suspicious"):
            # Step 6.1: Execute the NO GO scenario
            print("\nNO GO!")
            sys.exit(1)
        else:
            # Step 6.2: Upload the file to JFrog
            print("\nGO!")
            upload_to_jfrog(local_file, "TEST")
        
        return True

    except Exception as exc:
        print(f"FAILED: {file_name}")
        print(f"  Error: {exc}")

        return False


def main():
    print("=" * 60)
    print("Box folder check")
    print("=" * 60)

    print(f"Folder ID: {FOLDER_ID}")
    print(f"Download directory: {DOWNLOAD_DIR}")

    downloader = BoxDownloader(
        client_id = BOX_CLIENT_ID,
        client_secret = BOX_CLIENT_SECRET,
        enterprise_id = BOX_ENTERPRISE_ID
    )
    
#    files = list_folder_files()
    files = downloader.list_folder_items(FOLDER_ID)

    if not files:
        print("No files found in Box.")
        return

    print(f"Found {len(files)} file(s).")
    print()

    successful = 0
    failed = 0

    for file_info in files:
        if process_file(file_info, downloader):
            successful += 1
        else:
            failed += 1

        print()

    print("=" * 60)
    print("Summary")
    print("=" * 60)
    print(f"Found:      {len(files)}")
    print(f"Successful: {successful}")
    print(f"Failed:     {failed}")
    print("=" * 60)

    # Make GitHub Actions mark the job as failed if any file
    # could not be downloaded/deleted.
    if failed > 0:
        sys.exit(1)


if __name__ == "__main__":
    try:
        main()

    except requests.HTTPError as exc:
        print("Box API request failed.", file=sys.stderr)

        if exc.response is not None:
            print(
                f"HTTP status: {exc.response.status_code}",
                file=sys.stderr,
            )
            print(
                exc.response.text,
                file=sys.stderr,
            )

        sys.exit(1)

    except Exception as exc:
        print(f"Fatal error: {exc}", file=sys.stderr)
        sys.exit(1)
