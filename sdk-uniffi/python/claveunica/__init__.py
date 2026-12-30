"""The API generated from Rust, with objects that refuse to be copied."""

from .claveunica import *  # noqa: F403

# Private: only claveunica-asgi uses it. UniFFI drops a leading underscore, so rename it here.
_embedded_login = embedded_login  # noqa: F405
del embedded_login  # noqa: F821


# The generated text contains the RUN and the names, and str() and f-strings use it.
Identity.__str__ = Identity.__repr__ = lambda self: "Identity([redacted])"  # noqa: F405


def _refuse_copy(self):
    raise TypeError(f"Cannot copy or pickle {type(self).__name__}. Pass the same object instead.")


# UniFFI objects own a native pointer. A copy would share it, and Rust would free it twice.
for _value in list(globals().values()):
    if hasattr(_value, "_uniffi_make_instance"):
        _value.__reduce__ = _refuse_copy
