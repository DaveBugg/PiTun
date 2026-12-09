"""Run in a disposable Chromium profile. All validation uses the normal TLS verifier."""
import argparse
import json
from pathlib import Path
import subprocess

from selenium import webdriver
from selenium.common.exceptions import WebDriverException
from selenium.webdriver.support.ui import WebDriverWait

parser = argparse.ArgumentParser()
parser.add_argument("case", choices=["panel", "substitute", "no-client"])
parser.add_argument("address")
parser.add_argument("--port", type=int)
args = parser.parse_args()
name = "preview-panel.home.arpa"
url = f"https://{name}:19443/"
db = Path.home() / ".pki/nssdb"
db.mkdir(parents=True)
new_db = Path.home() / ".local/share/pki/nssdb"
new_db.parent.mkdir(parents=True)
new_db.symlink_to(db)
def run(*cmd):
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL)
run("certutil", "-N", "-d", "sql:" + str(db), "--empty-password")
run("certutil", "-A", "-d", "sql:" + str(db), "-n", "preview panel authority", "-t", "C,,",
    "-i", "/operator/panel-ca.crt")
if args.case != "no-client":
    run("pk12util", "-i", "/operator/browser.p12", "-d", "sql:" + str(db), "-w", "/operator/password.txt")

opts = webdriver.ChromeOptions()
opts.add_argument("--headless")
opts.add_argument("--no-sandbox")  # disposable non-root test container
opts.add_argument("--disable-dev-shm-usage")
opts.add_argument("--no-proxy-server")
port = args.port or (19444 if args.case == "substitute" else 19443)
opts.add_argument(f"--host-resolver-rules=MAP {name}:19443 {args.address}:{port}")
opts.set_capability("acceptInsecureCerts", False)
opts.set_capability("goog:loggingPrefs", {"performance": "ALL"})
with webdriver.Chrome(options=opts) as browser:
    try:
        browser.get(url)
    except WebDriverException:
        if args.case == "panel":
            raise
    entries = [json.loads(e["message"])["message"] for e in browser.get_log("performance")]
    if args.case == "substitute":
        errors = [e["params"].get("errorText") for e in entries if e["method"] == "Network.loadingFailed"]
        assert "net::ERR_CERT_AUTHORITY_INVALID" in errors, errors
    elif args.case == "no-client":
        assert "400" in browser.page_source and "certificate" in browser.page_source.lower()
    else:
        WebDriverWait(browser, 12).until(lambda b: b.find_elements("css selector", "input[type=password]"))
    print(args.case, "passed")
