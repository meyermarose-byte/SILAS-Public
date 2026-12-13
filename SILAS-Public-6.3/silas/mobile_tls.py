"""Persistent private CA for iOS, with a renewable server certificate."""
from datetime import datetime, timedelta, timezone
from ipaddress import IPv4Address, ip_network
from pathlib import Path
import json
import os
import socket
import ssl
import tempfile

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID


LAN_RANGES = tuple(ip_network(network) for network in
                   ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))


def private_ip(value):
    address = IPv4Address(value)
    if not any(address in network for network in LAN_RANGES):
        raise ValueError("Use a private IPv4 address on your home network.")
    return address


def suggested_ip():
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.connect(("192.168.255.254", 443))
        return sock.getsockname()[0]


def atomic(path, data):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        temporary = Path(stream.name)
        try:
            with stream:
                stream.write(data)
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)


def key_bytes(key):
    return key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                             serialization.NoEncryption())


def certificate(name, key, issuer, now, lifetime):
    return (x509.CertificateBuilder().subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name)]))
            .issuer_name(issuer).public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(minutes=10)).not_valid_after(now + timedelta(days=lifetime)))


def tls_context(folder, address):
    address = private_ip(address)
    folder.mkdir(parents=True, exist_ok=True)
    now = datetime.now(timezone.utc)
    authority = folder / "authority.json"
    if authority.exists():
        saved = json.loads(authority.read_text(encoding="utf-8"))
        ca_key = serialization.load_pem_private_key(saved["key"].encode(), None)
        ca = x509.load_pem_x509_certificate(saved["certificate"].encode())
    else:
        ca_key = ec.generate_private_key(ec.SECP256R1())
        name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "SILAS Home Network CA")])
        ca = (certificate("SILAS Home Network CA", ca_key, name, now, 3650)
              .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
              .add_extension(x509.KeyUsage(False, False, False, False, False, True, True, False, False), critical=True)
              .sign(ca_key, hashes.SHA256()))
        atomic(authority, json.dumps({"key": key_bytes(ca_key).decode(),
                                     "certificate": ca.public_bytes(serialization.Encoding.PEM).decode()}).encode())
    atomic(folder / "SILAS Home Network CA.cer", ca.public_bytes(serialization.Encoding.DER))
    server_key = ec.generate_private_key(ec.SECP256R1())
    leaf = (certificate(str(address), server_key, ca.subject, now, 90)
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .add_extension(x509.SubjectAlternativeName([x509.IPAddress(address)]), critical=False)
            .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
            .sign(ca_key, hashes.SHA256()))
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    with tempfile.TemporaryDirectory(dir=folder) as temporary:
        chain, keyfile = Path(temporary) / "chain.pem", Path(temporary) / "key.pem"
        chain.write_bytes(leaf.public_bytes(serialization.Encoding.PEM) + ca.public_bytes(serialization.Encoding.PEM))
        keyfile.write_bytes(key_bytes(server_key))
        context.load_cert_chain(chain, keyfile)
    return context
