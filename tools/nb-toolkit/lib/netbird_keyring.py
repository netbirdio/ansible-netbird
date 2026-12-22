"""Optional Linux login-session storage. Never create a ring for the caller."""
import errno
import os
import sys

SESSION = -3
USER_SESSION = -5
# Possessor view/read/write/search/setattr only. No link or UID-wide grants.
PERMISSIONS = 0x2F000000


class SessionRing:
    def __init__(self):
        import ctypes as c
        self.c = c
        self.lib = c.CDLL("libkeyutils.so.1", use_errno=True)
        for name, args in {
            "keyctl_get_keyring_ID": [c.c_int, c.c_int],
            "keyctl_describe": [c.c_int, c.c_void_p, c.c_size_t],
            "keyctl_search": [c.c_int, c.c_char_p, c.c_char_p, c.c_int],
            "keyctl_read": [c.c_int, c.c_void_p, c.c_size_t],
            "add_key": [c.c_char_p, c.c_char_p, c.c_void_p, c.c_size_t, c.c_int],
            "keyctl_setperm": [c.c_int, c.c_uint],
            "keyctl_set_timeout": [c.c_int, c.c_uint],
            "keyctl_update": [c.c_int, c.c_void_p, c.c_size_t],
            "keyctl_revoke": [c.c_int],
        }.items():
            fn = getattr(self.lib, name)
            fn.argtypes = args
            fn.restype = c.c_int if name == "add_key" else c.c_long
            fn.errcheck = self.check

        self.ring = self.lib.keyctl_get_keyring_ID(SESSION, 0)
        if self.ring == self.lib.keyctl_get_keyring_ID(USER_SESSION, 0):
            raise OSError("Shared user keyring")
        kind, owner, _group, perms, name = self.describe(self.ring)
        if (kind != "keyring" or name != "_ses" or int(owner) != os.getuid()
                or int(perms, 16) & 0x00FCFFFF):
            raise OSError("Expected a private anonymous session keyring")
        self.name = f"nb-toolkit:v1:{self.ring}".encode()

    @staticmethod
    def check(result, function, args):
        if result < 0:
            import ctypes
            code = ctypes.get_errno()
            raise OSError(code, os.strerror(code))
        return result

    def describe(self, serial):
        buf = self.c.create_string_buffer(512)
        if self.lib.keyctl_describe(serial, buf, len(buf)) > len(buf):
            raise OSError("Oversized key description")
        return buf.value.decode().split(";", 4)

    def find(self):
        try:
            key = self.lib.keyctl_search(self.ring, b"user", self.name, 0)
        except OSError as error:
            if error.errno in (errno.ENOKEY, errno.EKEYREVOKED, errno.EKEYEXPIRED):
                return None
            raise
        # Searches are recursive. Reject matches in linked user-wide rings.
        ids = (self.c.c_int * 1024)()
        size = self.lib.keyctl_read(self.ring, ids, self.c.sizeof(ids))
        if size > self.c.sizeof(ids) or key not in ids[:size // self.c.sizeof(self.c.c_int)]:
            raise OSError("Credential outside session keyring")
        _kind, owner, _group, perms, _name = self.describe(key)
        if int(owner) != os.getuid() or int(perms, 16) != PERMISSIONS:
            raise OSError("Unexpected credential permissions")
        return key

    def read(self):
        key = self.find()
        if key is None:
            return None
        buf = self.c.create_string_buffer(32767)
        size = self.lib.keyctl_read(key, buf, len(buf))
        if size > len(buf):
            raise OSError("Oversized session data")
        return key, buf.raw[:size]

    def renew(self, key, seconds):
        self.lib.keyctl_set_timeout(key, seconds)

    def save(self, data, seconds):
        self.clear()
        # Restrict access before adding any secret.
        key = self.lib.add_key(b"user", self.name, b"-", 1, self.ring)
        try:
            self.lib.keyctl_setperm(key, PERMISSIONS)
            if self.find() != key:
                raise OSError("Session key unavailable")
            self.lib.keyctl_update(key, data, len(data))
            self.renew(key, seconds)
        except BaseException:
            self.lib.keyctl_revoke(key)
            raise

    def clear(self):
        key = self.find()
        if key is not None:
            self.lib.keyctl_revoke(key)


def available():
    if sys.platform == "linux":
        try:
            return SessionRing()
        except (OSError, ImportError, AttributeError, ValueError):
            pass
    return None
