import inspect
from collections.abc import Mapping

from versionedobj.object import CustomValue, VersionedObject
from versionedobj.serializer import Serializer
from versionedobj.exceptions import LoadObjectError, InputValidationError


class ListField(CustomValue):
    """
    List class that allows putting a sequence of VersionedObject instances in a
    single VersionedObject field. Behaves like a regular python list, except that it
    can only contain VersionedObject instances, and can only contain instances of
    the same VersionedObject class.
    """
    def __init__(self, arg):
        self._obj_class = None
        self._values = []

        if inspect.isclass(arg) and issubclass(arg, VersionedObject):
            # Arg is the object class for this list
            self._obj_class = arg
        else:
            # Arg is an interable of instance values
            iterable = True
            try:
                _ = [i for i in arg]
            except TypeError:
                iterable = False

            if iterable:
                for i in arg:
                    if not isinstance(i, VersionedObject):
                        raise ValueError("ListField may only contain VersionedObject instances")

                    if self._obj_class is None:
                        self._obj_class = i.__class__
                    else:
                        if self._obj_class != i.__class__:
                            raise ValueError("ListField may only contain objects of the same class")

                    self._values.append(i)

        if self._obj_class is None:
            raise ValueError("Invalid argument, provide a VersionedObject class or a list of VersionedObject instances")

        self._serializer = Serializer(self._obj_class)

    def _check_value(self, v):
        if not isinstance(v, self._obj_class):
            raise ValueError(f"Only instances of the {self._obj_class.__name__} class can be added to this list")

    def _check_index(self, i):
        if i >= len(self._values):
            raise IndexError("List index out of bounds")

    def __str__(self):
        return str(self._values)

    def __repr__(self):
        return self.__str__()

    def __getitem__(self, i):
        self._check_index(i)
        return self._values[i]

    def __setitem__(self, i, v):
        self._check_index(i)
        self._check_value(v)
        self._values[i] = v

    def __delitem__(self, i):
        self._check_index(i)
        del self._values[i]

    def __len__(self):
        return len(self._values)

    def __iter__(self):
        return (i for i in self._values)

    def __add__(self, other):
        if isinstance(other, ListField):
            othervals = other._values
        else:
            othervals = other

        return ListField(self._values + list(othervals))

    def __iadd__(self, other):
        if isinstance(other, ListField):
            othervals = other._values
        else:
            othervals = other

        self._values += list(othervals)
        return self

    def __eq__(self, other):
        if isinstance(other, ListField):
            othervals = other._values
        else:
            othervals = other

        return list(self._values) == list(othervals)

    def append(self, v):
        """
        Append a value to the list

        :param versionedobj.VersionedObject v: value to append
        :raises ValueError: if v is not an instance of a VersionedObject
        """
        self._check_value(v)
        self._values.append(v)

    def insert(self, i, v):
        """
        Insert a value at a specific position in the list

        :param int i: list position to insert new item at
        :param versionedobj.VersionedObject v: value to insert
        :raises ValueError: if v is not an instance of a VersionedObject
        :raises IndexError: if i is not a valid index in the list
        """
        self._check_index(i)
        self._check_value(v)
        self._values.insert(i, v)

    def to_dict(self):
        """
        Convert the list to JSON-serializable dict

        :return: serialized dict
        """
        return [self._serializer.to_dict(i) for i in self._values]

    def from_dict(self, attrs):
        """
        Populate the list with data from a dict. If loading any item fails, the
        existing list contents are not changed.

        :raises versionedobj.exceptions.InputValidationError: if the data is not a list of\
            dicts, or if validation of an item fails
        :raises versionedobj.exceptions.LoadObjectError: if an item could not be\
            migrated to the current version
        """
        self._values = self._load_items(attrs)

    def _load_items(self, attrs):
        """
        Create new object instances from serialized data, without changing the list
        """
        name = self._obj_class.__name__

        try:
            items = None if isinstance(attrs, (str, Mapping)) else list(attrs)
        except TypeError:
            items = None

        if items is None:
            raise InputValidationError(f"Expected a list of {name} items, got {type(attrs).__name__}")

        values = []
        for i, d in enumerate(items):
            if not isinstance(d, Mapping):
                raise InputValidationError(f"Invalid {name} item at list index {i}: expected a dict, "
                                           f"got {type(d).__name__}")

            ins = self._obj_class()
            try:
                result = self._serializer.from_dict(d, ins)
            except InputValidationError as e:
                raise InputValidationError(f"Invalid {name} item at list index {i}: {e}") from e

            if (result is not None) and (not result.success):
                raise LoadObjectError(f"Unable to migrate {name} item at list index {i} from version "
                                      f"{result.old_version} to {result.target_version} "
                                      f"(reached {result.version_reached})")

            values.append(ins)

        return values

    def _vobj__prepare_load(self, attrs):
        if type(self).from_dict is not ListField.from_dict:
            # A subclass has custom loading behaviour, which must not be bypassed
            return None

        values = self._load_items(attrs)

        def load():
            self._values = values

        return load
