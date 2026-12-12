"""Atomic writes for private deployment files."""

import os
import re
import stat
import tempfile


def private_write(path, value):
    """Atomic writes protect existing configuration if generation fails."""
    descriptor, temporary = tempfile.mkstemp(prefix=".lab-", dir=path.parent)
    try:
        with os.fdopen(descriptor, "w") as output:
            output.write(value)
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


IMAGE_ID = re.compile(r"sha256:[a-f0-9]{64}")


def read_image_receipt(path, product):
    """Only immutable Docker IDs authorize image cleanup. Ignore historical tags."""
    images = set()
    try:
        with open(path, encoding="utf-8", opener=lambda name, flags: os.open(name, flags | os.O_NOFOLLOW | os.O_NONBLOCK)) as saved:
            info = os.fstat(saved.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise ValueError("Invalid deployment image receipt.")
            for line in saved:
                reference = line.rstrip("\n")
                if IMAGE_ID.fullmatch(reference):
                    images.add(reference)
                elif product == "cribl" and re.fullmatch(r"cribl/cribl:[4-9]\.[0-9]{1,2}\.[0-9]{1,2}", reference):
                    continue
                elif (product == "elastic" and not reference.startswith("sha256:")
                      and re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._/@:-]*", reference)):
                    continue
                else:
                    raise ValueError("The saved deployment image reference is invalid.")
    except FileNotFoundError:
        pass
    return images


def write_image_receipt(path, images):
    if not images or any(not IMAGE_ID.fullmatch(image) for image in images):
        raise ValueError("Docker returned incomplete or invalid container image identifiers.")
    private_write(path, "\n".join(sorted(set(images))) + "\n")
