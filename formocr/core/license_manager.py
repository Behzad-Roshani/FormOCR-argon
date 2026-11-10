# -*- coding: utf-8 -*-
"""
Offline Hardware-Locked Cryptographic Licensing (RSA 2048-bit PSS + SHA-256).
Implements Section 4.2 & Milestone 7:
- Generates immutable Machine ID (`FOCR-XXXX-XXXX-XXXX`) from Windows Motherboard UUID & CPU ID.
- Validates `license.key` offline against the embedded Vendor RSA-2048 Public Key.
"""
import os
import json
import hashlib
import platform
import subprocess
import datetime
from typing import Dict, Any, Tuple

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding

EMBEDDED_PUBLIC_KEY_PEM = """-----BEGIN PUBLIC KEY-----
MIIBIjANBgkqhkiG9w0BAQEFAAOCAQ8AMIIBCgKCAQEA3u7e2yGr6odU85pq5M3V
9sA0vAqgjyPgdVB0JiUq31j9+ybH6S2QfxWfrblvc02SaM6rBblG+eCL3za9D0qh
Gjj5aqlcgbaZ8lTl2z3oiDpglF+4k1mfr9QpnCN57/9T2F+EZzEIKHkSFNbcQu48
AIuWm7X3IhLnMot/Ty6j8NQc260YQi37wjhC3D7DCHM3plJjQBCHwdWvYdZmVrcx
TRZmFBghHCBXArpjRLD/e375WEoMa/zsb3KO6Fgu3j5m1MZ+aCdtO7LdHipO56B1
+z+7mzOv6kAvIWboGD3TzWKUJ8yytKJPlb952GWBBexj/RveO1v9vAUFWzETK1JZ
0wIDAQAB
-----END PUBLIC KEY-----
"""


class LicenseManager:
    @staticmethod
    def get_machine_id() -> str:
        raw_parts = []
        if platform.system().lower() == "windows":
            for cmd in [
                ["wmic", "csproduct", "get", "uuid"],
                ["wmic", "cpu", "get", "processorid"],
            ]:
                try:
                    out = subprocess.check_output(cmd, stderr=subprocess.DEVNULL, creationflags=0x08000000).decode("utf-8", errors="ignore")
                    lines = [ln.strip() for ln in out.splitlines() if ln.strip()]
                    if len(lines) > 1:
                        raw_parts.append(lines[1])
                except Exception:
                    pass
        if not raw_parts:
            raw_parts.append(platform.node() + "|" + platform.machine() + "|" + platform.processor())

        digest = hashlib.sha256("|".join(raw_parts).encode("utf-8")).hexdigest().upper()
        return f"FOCR-{digest[0:4]}-{digest[4:8]}-{digest[8:12]}"

    @staticmethod
    def verify_license_file(license_path: str = "license.key") -> Tuple[bool, str, Dict[str, Any]]:
        if not os.path.exists(license_path):
            return (False, "License file (license.key) not found", {})

        try:
            with open(license_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            payload_str = data.get("payload", "")
            signature_hex = data.get("signature", "")
            signature = bytes.fromhex(signature_hex)

            pub_key = serialization.load_pem_public_key(EMBEDDED_PUBLIC_KEY_PEM.encode("utf-8"))
            pub_key.verify(
                signature,
                payload_str.encode("utf-8"),
                padding.PSS(mgf=padding.MGF1(hashes.SHA256()), salt_length=padding.PSS.MAX_LENGTH),
                hashes.SHA256()
            )

            payload = json.loads(payload_str)
            local_mid = LicenseManager.get_machine_id()
            lic_mid = payload.get("machine_id", "")

            if lic_mid != "ANY" and lic_mid != local_mid:
                return (False, f"Hardware mismatch (Current Machine ID: {local_mid})", payload)

            expires_at = payload.get("expires_at", "2099-12-31")
            exp_date = datetime.date.fromisoformat(expires_at)
            today = datetime.date.today()
            if today > exp_date:
                return (False, f"License expired on {expires_at}", payload)

            return (True, f"Commercial License Active — {payload.get('client_name', 'Industrial Client')} (Valid until {expires_at})", payload)
        except Exception as e:
            return (False, f"Invalid or tampered license signature: {e}", {})

    @staticmethod
    def sign_license_payload(
        private_key_pem: str,
        client_name: str,
        machine_id: str,
        expires_at: str,
        max_templates: int = 999
    ) -> Dict[str, str]:
        payload_dict = {
            "client_name": client_name,
            "expires_at": expires_at,
            "issued_at": datetime.date.today().isoformat(),
            "machine_id": machine_id.strip(),
            "max_templates": max_templates,
            "product": "FormOCR Industrial Edition",
            "version": "1.0"
        }
        payload_str = json.dumps(payload_dict, sort_keys=True, ensure_ascii=False)
        priv_key = serialization.load_pem_private_key(private_key_pem.encode("utf-8"), password=None)
        sig = priv_key.sign(
            payload_str.encode("utf-8"),
            padding.PSS(mgf=padding.MGF1(hashes.SHA256()), salt_length=padding.PSS.MAX_LENGTH),
            hashes.SHA256()
        )
        return {
            "payload": payload_str,
            "signature": sig.hex()
        }
