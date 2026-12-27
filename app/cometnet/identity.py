"""CometNet node identity — ECDSA SECP256K1 keypair, PEM persistence,
node_id = sha256(DER public key) hex."""

import hashlib
from pathlib import Path

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.ec import (
    EllipticCurvePrivateKey,
    EllipticCurvePublicKey,
)

KEYS_DIR = Path("data/cometnet")
PRIVATE_KEY_FILE = "node_private_key.pem"


class NodeIdentity:
    def __init__(self, keys_dir: Path | None = None, password: str | None = None):
        self._keys_dir = keys_dir or KEYS_DIR
        self._password = (password or "").encode() or None
        self._private_key: EllipticCurvePrivateKey | None = None
        self._public_key: EllipticCurvePublicKey | None = None
        self._node_id: str | None = None

    @property
    def node_id(self) -> str:
        if self._node_id is None:
            raise RuntimeError("identity not initialized")
        return self._node_id

    @property
    def public_key(self) -> EllipticCurvePublicKey:
        return self._public_key

    @property
    def public_key_bytes(self) -> bytes:
        return self._public_key.public_bytes(
            encoding=serialization.Encoding.DER,
            format=serialization.PublicFormat.SubjectPublicKeyInfo,
        )

    @property
    def public_key_hex(self) -> str:
        return self.public_key_bytes.hex()

    def load_or_generate(self) -> None:
        key_path = self._keys_dir / PRIVATE_KEY_FILE
        if key_path.exists():
            raw = key_path.read_bytes()
            try:
                self._private_key = serialization.load_pem_private_key(
                    raw, password=self._password)
            except ValueError:
                self._private_key = serialization.load_pem_private_key(
                    raw, password=None)
                if self._password:
                    key_path.write_bytes(self._private_key.private_bytes(
                        encoding=serialization.Encoding.PEM,
                        format=serialization.PrivateFormat.PKCS8,
                        encryption_algorithm=serialization.BestAvailableEncryption(
                            self._password)))
                    key_path.chmod(0o600)
            self._public_key = self._private_key.public_key()
        else:
            self._private_key = ec.generate_private_key(ec.SECP256K1())
            self._public_key = self._private_key.public_key()
            key_path.parent.mkdir(parents=True, exist_ok=True)
            enc = (serialization.BestAvailableEncryption(self._password)
                   if self._password else serialization.NoEncryption())
            key_path.write_bytes(self._private_key.private_bytes(
                encoding=serialization.Encoding.PEM,
                format=serialization.PrivateFormat.PKCS8,
                encryption_algorithm=enc))
            key_path.chmod(0o600)
        self._node_id = node_id_from_public_key(self.public_key_hex)

    def sign(self, data: bytes) -> bytes:
        return self._private_key.sign(data, ec.ECDSA(hashes.SHA256()))

    def sign_hex(self, data: bytes) -> str:
        return self.sign(data).hex()


def node_id_from_public_key(public_key_hex: str) -> str:
    return hashlib.sha256(bytes.fromhex(public_key_hex)).hexdigest()


def public_key_obj(public_key_hex: str) -> EllipticCurvePublicKey:
    return serialization.load_der_public_key(bytes.fromhex(public_key_hex))


def verify_hex(data: bytes, signature_hex: str, public_key_hex: str) -> bool:
    try:
        pk = public_key_obj(public_key_hex)
        pk.verify(bytes.fromhex(signature_hex), data, ec.ECDSA(hashes.SHA256()))
        return True
    except (InvalidSignature, ValueError, TypeError):
        return False
