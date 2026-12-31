"""The API generated from Rust, with objects that refuse to be copied."""

from functools import wraps as _wraps
from inspect import signature as _signature

from .claveunica import *  # noqa: F403
from .claveunica import Client as Client

# Private: only claveunica-asgi uses it. UniFFI drops a leading underscore, so rename it here.
_embedded_login = embedded_login  # noqa: F405
del embedded_login  # noqa: F821


# The generated text contains the RUN and the names, and str() and f-strings use it.
Identity.__str__ = Identity.__repr__ = lambda self: "Identity([redacted])"  # noqa: F405


def _check_durations(constructor):
    signature = _signature(constructor)

    @_wraps(constructor)
    def checked(*args, **kwargs):
        arguments = signature.bind(*args, **kwargs).arguments
        for field in ("flow_lifetime_seconds", "provider_timeout_seconds"):
            if isinstance(arguments.get(field), bool):
                raise TypeError(f"{field} requires integer seconds, not bool")
        return constructor(*args, **kwargs)

    return checked


# UniFFI converts True to 1 before Rust can distinguish it from a one-second timeout.
Client.__init__ = _check_durations(Client.__init__)
if hasattr(Client, "for_testing"):
    Client.for_testing = classmethod(_check_durations(Client.for_testing.__func__))


def _refuse_copy(self):
    raise TypeError(f"Cannot copy or pickle {type(self).__name__}. Pass the same object instead.")


# UniFFI objects own a native pointer. A copy would share it, and Rust would free it twice.
for _value in list(globals().values()):
    if hasattr(_value, "_uniffi_make_instance"):
        _value.__reduce__ = _refuse_copy
