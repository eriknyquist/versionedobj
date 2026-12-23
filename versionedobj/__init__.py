__version__ = "3.0.0"

from versionedobj.types import ListField
from versionedobj.object import VersionedObject, CustomValue, MigrationResult, migration, add_migration
from versionedobj.serializer import Serializer, FileLoader
from versionedobj.exceptions import LoadObjectError, MigrationError, InvalidFilterError, InputValidationError, InvalidVersionAttributeError

# Without this, "import *" would include the names of all modules, and hide the builtin "object" type
__all__ = [
    "ListField",
    "VersionedObject",
    "CustomValue",
    "MigrationResult",
    "migration",
    "add_migration",
    "Serializer",
    "FileLoader",
    "LoadObjectError",
    "MigrationError",
    "InvalidFilterError",
    "InputValidationError",
    "InvalidVersionAttributeError",
]
