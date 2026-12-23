import inspect
from collections.abc import Mapping, MutableSequence

from versionedobj.object import CustomValue, VersionedObject
from versionedobj.serializer import Serializer
from versionedobj.utils import _obj_to_dict
from versionedobj.exceptions import MigrationError, InputValidationError


class ListField(CustomValue, MutableSequence):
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
            # Arg is an iterable of instance values. Only iterate over it once, it may be a generator
            try:
                values = list(arg)
            except TypeError:
                values = []

            if isinstance(arg, ListField):
                self._obj_class = arg._obj_class

            for i in values:
                if not isinstance(i, VersionedObject):
                    raise ValueError("ListField may only contain VersionedObject instances")

                if self._obj_class is None:
                    self._obj_class = i.__class__

                self._check_value(i)

            self._values = values

        if self._obj_class is None:
            raise ValueError("Invalid argument, provide a VersionedObject class or a list of VersionedObject instances")

        self._serializer = Serializer()

    def _check_value(self, v):
        # Instances of sub-classes are not allowed, because the class of each item is not saved,
        # and all items are loaded as instances of the same class
        if v.__class__ is not self._obj_class:
            raise ValueError(f"Only instances of the {self._obj_class.__name__} class can be added to this list")

    def _check_values(self, values):
        values = list(values)
        for v in values:
            self._check_value(v)

        return values

    def _new_list(self, values):
        # Keep the same class, and any other attributes, if this is a sub-class of ListField
        ret = self.__class__.__new__(self.__class__)
        ret.__dict__.update(self.__dict__)
        ret._values = values
        return ret

    def __str__(self):
        return str(self._values)

    def __repr__(self):
        return self.__str__()

    def __getitem__(self, i):
        if isinstance(i, slice):
            return self._new_list(self._values[i])

        return self._values[i]

    def __setitem__(self, i, v):
        if isinstance(i, slice):
            self._values[i] = self._check_values(v)
        else:
            self._check_value(v)
            self._values[i] = v

    def __delitem__(self, i):
        del self._values[i]

    def __len__(self):
        return len(self._values)

    def __iter__(self):
        return (i for i in self._values)

    def __add__(self, other):
        return self._new_list(self._values + self._check_values(other))

    def __radd__(self, other):
        return self._new_list(self._check_values(other) + self._values)

    def __iadd__(self, other):
        self.extend(other)
        return self

    def __eq__(self, other):
        if isinstance(other, ListField):
            return self._values == other._values

        if isinstance(other, list):
            return self._values == other

        return NotImplemented

    def append(self, v):
        """
        Append a value to the list

        :param versionedobj.VersionedObject v: value to append
        :raises ValueError: if v is not an instance of the class that this list contains
        """
        self._check_value(v)
        self._values.append(v)

    def insert(self, i, v):
        """
        Insert a value at a specific position in the list

        :param int i: list position to insert new item at
        :param versionedobj.VersionedObject v: value to insert
        :raises ValueError: if v is not an instance of the class that this list contains
        :raises IndexError: if i is greater than the length of the list
        """
        if i > len(self._values):
            raise IndexError("List index out of bounds")

        self._check_value(v)
        self._values.insert(i, v)

    def extend(self, values):
        """
        Append multiple values to the list. If any value is invalid, the list is not changed.

        :param values: iterable of values to append
        :raises ValueError: if any value is not an instance of the class that this list contains
        """
        self._values.extend(self._check_values(values))

    def clear(self):
        """
        Remove all values from the list
        """
        self._values.clear()

    def copy(self):
        """
        Create a new list containing the same values

        :return: new list
        :rtype: ListField
        """
        return self._new_list(self._values.copy())

    def __copy__(self):
        return self._new_list(self._values.copy())

    def sort(self, *, key=None, reverse=False):
        """
        Sort the list in place

        :param callable key: function that returns the value to sort by, for a list item
        :param bool reverse: if True, sort in descending order
        """
        self._values.sort(key=key, reverse=reverse)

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
        :raises versionedobj.exceptions.MigrationError: if an item could not be\
            migrated to the current version
        """
        self._values = self._load_items(attrs)

    def _load_items(self, attrs, copy_values=True):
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
            if type(d) is not dict and not isinstance(d, Mapping):
                raise InputValidationError(f"Invalid {name} item at list index {i}: expected a dict, "
                                           f"got {type(d).__name__}")

            ins = self._obj_class()
            try:
                self._serializer._load(d, ins, copy_values=copy_values)
            except InputValidationError as e:
                raise InputValidationError(f"Invalid {name} item at list index {i}: {e}") from e
            except MigrationError as e:
                raise MigrationError(f"Invalid {name} item at list index {i}: {e}", e.result) from e

            values.append(ins)

        return values

    def _vobj__to_dict(self, copy_values):
        if type(self).to_dict is not ListField.to_dict:
            # A subclass has custom saving behaviour, which must not be bypassed
            return super()._vobj__to_dict(copy_values)

        return [_obj_to_dict(i, copy_values=copy_values) for i in self._values]

    def _vobj__prepare_load(self, attrs, copy_values):
        if type(self).from_dict is not ListField.from_dict:
            # A subclass has custom loading behaviour, which must not be bypassed
            return None

        values = self._load_items(attrs, copy_values)

        def load():
            self._values = values

        return load
