"""Creating, renaming and deleting the profiles stored on a mouse. Port of BridgeClient+OnboardProfiles.

The rules are the same on USB and Bluetooth, so device.Mouse and bluetooth.BluetoothMouse share them and
only supply the messages. A profile is only ever created in a slot the mouse lists as empty."""

import re
import uuid

from . import protocol
from .transport import CommandRejected, OpenSnekError

BASE = 1                # always there; cannot be deleted
LENGTH = 250            # bytes that describe a profile: identifier, name, owner, then unused space
NAME, OWNER = slice(0x10, 0x74), slice(0x74, 0xB4)
NAME_LENGTH = 100
# Written when no profile on the mouse names an owner; the value OpenSnek uses, which Razer Synapse accepts.
DEFAULT_OWNER = b"31933b5452df5708882d4fb55d0b2905f16d829500fe936c56f98d5cd0241a76"


def checked_name(text):
    """The mouse stores plain English characters only."""
    name = "".join(c for c in text if " " <= c <= "~").strip()[:NAME_LENGTH].strip()
    if not name:
        raise ValueError("Use letters, numbers or common symbols for the name.")
    return name


def owner_of(description):
    owner = bytes(description[OWNER])
    return owner if re.fullmatch(rb"[0-9a-fA-F]{64}", owner) else None


def described(name, owner=None, description=None):
    """The description with this name. Everything else in an existing valid one is kept."""
    data = bytearray(description or bytes(LENGTH))
    if not any(data[:16]) or data[:16] == b"\xff" * 16:
        data[:16] = uuid.uuid4().bytes_le
    if not owner_of(data):
        data[OWNER] = owner or DEFAULT_OWNER
    data[NAME] = name.encode("ascii").ljust(NAME_LENGTH, b"\0")
    return bytes(data)


class OnboardProfiles:
    """Mixed into both kinds of mouse, which provide the methods starting with `_slot`."""

    def _assigned(self):
        assigned = self._slot_list() if self._multi else None
        if not assigned or BASE not in assigned:
            raise CommandRejected("The mouse did not list its stored profiles, so nothing was changed.")
        return assigned

    def get_onboard_names(self):
        if not self._multi:
            return {}
        names = {}
        for number in self._slot_list() or ():
            start = self._slot_read(number, NAME.stop)
            names[number] = (protocol.clean_name(start[NAME]) if start else None) or f"Profile {number}"
        return names

    def activate_onboard(self, number):
        if number not in self._assigned():
            raise CommandRejected(f"Onboard profile {number} is empty.")
        self._select_onboard(number)

    def create_onboard(self, name):
        """Copy the profile in use to an empty slot. Returns its number."""
        name, assigned, source = checked_name(name), self._assigned(), self._target()
        free = [n for n in range(BASE + 1, self.profile.onboard_profiles + 1) if n not in assigned]
        if source not in assigned:
            raise CommandRejected("The mouse did not list its stored profiles, so nothing was changed.")
        if not free:
            raise CommandRejected(f"All {self.profile.onboard_profiles} profiles on the mouse are in use. Delete one first.")
        number = free[0]
        found = (self._slot_read(n, LENGTH) for n in assigned)
        owner = next((owner_of(d) for d in found if d and owner_of(d)), None)
        self._slot_create(number)
        try:
            self._describe(number, described(name, owner))
            self._slot_copy(source, number)
            self._verify("profile", number in self._assigned())
        except OpenSnekError:
            try:
                self._slot_erase(number)  # it was empty before, so leave no half-made profile behind
            except OpenSnekError:
                pass
            raise
        return number

    def rename_onboard(self, number, name):
        name = checked_name(name)
        if number not in self._assigned():
            raise CommandRejected(f"Onboard profile {number} is empty.")
        old = self._slot_read(number, LENGTH)
        if old is None:
            raise CommandRejected("The mouse did not report this profile's details, so nothing was changed.")
        self._describe(number, described(name, description=old))

    def _describe(self, number, data):
        self._slot_write(number, data)
        kept = self._slot_read(number, OWNER.stop)
        self._verify("profile name", kept is not None and kept[:OWNER.stop] == data[:OWNER.stop])

    def delete_onboard(self, number):
        if number == BASE:
            raise CommandRejected("The first profile on the mouse cannot be deleted.")
        before = self._assigned()
        if number not in before:
            raise CommandRejected(f"Onboard profile {number} is already empty.")
        if self._target() == number:
            self._select_onboard(BASE)
        try:
            self._slot_erase(number)
        except CommandRejected:
            raise CommandRejected("The mouse refused to delete the profile.") from None
        if number in self._assigned():
            raise CommandRejected("The mouse still lists the profile after deleting it.")
