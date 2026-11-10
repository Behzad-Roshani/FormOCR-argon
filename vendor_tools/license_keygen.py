# -*- coding: utf-8 -*-
"""
Vendor Offline License Generator (Keygen) for FormOCR Industrial Edition.
Generates hardware-locked RSA-2048 signed `license.key` files for customer Machine IDs.
"""
import os
import sys
import json
import datetime

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
from formocr.core.license_manager import LicenseManager


def generate_key_cli():
    priv_path = os.path.join(os.path.dirname(__file__), "vendor_private_key.pem")
    if not os.path.exists(priv_path):
        print("Error: vendor_private_key.pem not found!")
        return
    with open(priv_path, "r", encoding="utf-8") as f:
        priv_pem = f.read()

    print("=== FormOCR Industrial Edition — Vendor RSA-2048 License Generator ===")
    client = input("Client / Company Name [Factory QA Lab]: ").strip() or "Factory QA Lab"
    mid = input("Customer Machine ID (or ANY for universal license) [ANY]: ").strip() or "ANY"
    default_exp = (datetime.date.today() + datetime.timedelta(days=365)).isoformat()
    exp = input(f"Expiration Date (YYYY-MM-DD) [{default_exp}]: ").strip() or default_exp
    out_file = input("Output license file path [../license.key]: ").strip() or "../license.key"

    signed = LicenseManager.sign_license_payload(
        private_key_pem=priv_pem,
        client_name=client,
        machine_id=mid,
        expires_at=exp
    )
    with open(out_file, "w", encoding="utf-8") as f:
        json.dump(signed, f, indent=2, ensure_ascii=False)
    print(f"\n[+] License file successfully generated and signed: {os.path.abspath(out_file)}")


if __name__ == "__main__":
    generate_key_cli()
