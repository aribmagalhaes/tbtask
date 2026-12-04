"""Opaque production IDs. This module remains with the private generator."""

from hashlib import blake2b

NAMING_KEY=bytes.fromhex("b83996959e521d3fe6e541bc886713c3a5e89771332d30f7552fd689de7e14ad")


def token(kind, seed, edition=""):
    material=f"{kind}/{seed}/{edition}".encode("ascii")
    return blake2b(material,key=NAMING_KEY,digest_size=11).hexdigest()
