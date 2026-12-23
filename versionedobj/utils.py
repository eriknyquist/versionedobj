import copy
from collections.abc import Mapping, MutableSequence, Set

from versionedobj.exceptions import InvalidFilterError


class _ObjField(object):
    """
    Represents a dynamic view of a single field in a versioned object. Can be used
    to access the same field in either a VersionedConfig instance, or a dict
    """

    obj_class = None

    def __init__(self, parents, fieldname, value, parent_obj=None, is_new_object=False):
        self.parents = parents
        self.fieldname = fieldname
        self.value = value
        self.parent_obj = parent_obj        # Object instance that directly contains the field
        self.is_new_object = is_new_object  # True if value is a new nested object, created for loading

    @classmethod
    def set_obj_class(cls, obj_class):
        cls.obj_class = obj_class

    def __str__(self):
        return f"Field({self.parents}, {self.fieldname}, {self.value})"

    def __repr__(self):
        return self.__str__()

    def dot_name(self):
        """
        Get the full object name, with sub-object names separated by dots
        """
        return '.'.join(self.parents + [self.fieldname])

    def set_obj_field(self, parent_obj):
        """
        Set the field value on the provided VersionedObject instance

        :param parent_obj: object instance to set field on
        """
        obj = parent_obj

        if self.parents:
            for pname in self.parents:

                obj = getattr(obj, pname)

        return setattr(obj, self.fieldname, self.value)

    def set_dict_field(self, parent_attrs):
        """
        Set the field on the provided dict

        :param parent_attrs: dict to set field on
        """
        attrs = parent_attrs

        if self.parents:
            for pname in self.parents:
                if pname not in attrs:
                    attrs[pname] = {}

                attrs = attrs[pname]

        attrs[self.fieldname] = self.value
        return parent_attrs


def _iter_obj_attrs(obj):
    """
    Generator that iterates over all attributes in a class object's __dict__, skipping over anything
    that starts with "__" or with "_vobj__"
    """
    for n in obj.__dict__:
        if n.startswith('__') or n.startswith('_vobj__'):
            continue

        yield n


def _is_instance_field(obj, name):
    """
    Check if a name is the name of a field in a versioned object instance. This is not the case
    for methods, or for internal attributes like __dict__. It is also not the case for instance
    attributes that belong to a descriptor in the class, e.g. functools.cached_property.
    """
    if name not in obj.__dict__ or name.startswith('__') or name.startswith('_vobj__'):
        return False

    return not hasattr(type(getattr(type(obj), name, None)), '__get__')


def _field_matches(dotname, name):
    """
    Check if a field is selected by a name in an 'only' or 'ignore' list. The name can be the
    full name of the field, or the name of a nested object that contains the field.
    """
    return dotname == name or dotname.startswith(name + '.')


def _field_should_be_skipped(dotname, only, ignore):
    """
    Check if a field should be skipped based on 'only' and 'ignore' parameters

    :param list only: List of 'only' names
    :param list ignore: List of 'ignore' names
    """
    if only:
        found = False
        for n in only:
            if _field_matches(dotname, n):
                found = True
                break

        return not found

    for n in ignore:
        if _field_matches(dotname, n):
            return True


def _walk_obj_attrs(parent_obj, only=[], ignore=[]):
    """
    Walk all fields (including nested fields) in a versioned object, and
    generate an _ObjField instance for each field

    :param parent_obj: Versioned object to walk
    :param list only: List of 'only' names
    :param list ignore: List of 'ignore' names
    """
    obj_stack = [(None, [], parent_obj)]

    while obj_stack:
        fieldname, parents, obj = obj_stack.pop(0)

        for n in obj.__dict__:
            if not _is_instance_field(obj, n):
                continue

            p = parents if fieldname is None else parents + [fieldname]
            value = obj.__dict__[n]
            field = _ObjField(p, n, value, obj)

            if isinstance(value, _ObjField.obj_class):
                obj_stack.append((n, p, value))
            else:
                if not _field_should_be_skipped(field.dot_name(), only, ignore):
                    yield field


def _check_filters(only, ignore):
    """
    Check that the values provided for the 'only' and 'ignore' parameters are usable
    """
    if only and ignore:
        raise InvalidFilterError("Cannot use both 'only' and 'ignore'")

    for name, value in (("only", only), ("ignore", ignore)):
        if isinstance(value, str):
            raise InvalidFilterError(f"'{name}' must be a list of names, not a string. Use {name}=['{value}'] instead")


def _check_filter_names(obj, names):
    """
    Check that all names in an 'only' or 'ignore' list are the names of fields in an object
    """
    for name in names:
        value = obj
        for n in name.split('.'):
            if value is None:
                # Nested object that is currently set to None, so the rest can't be checked
                break

            if not isinstance(value, _ObjField.obj_class) or not _is_instance_field(value, n):
                raise InvalidFilterError(f"{obj.__class__.__name__} object has no attribute '{name}'")

            value = value.__dict__[n]


def _copy_json_value(value):
    # Handle the types used in JSON data directly, since this is a lot faster than deepcopy
    cls = type(value)
    if cls in (str, int, float, bool, type(None)):
        return value

    if cls is list:
        return [_copy_json_value(v) for v in value]

    if cls is dict:
        return {k: _copy_json_value(value[k]) for k in value}

    try:
        return copy.deepcopy(value)
    except Exception:
        return value


def _copy_value(value):
    """
    Copy a field value, so that changing the copy does not affect the original. Objects that
    cannot be copied (e.g. locks and modules) are shared.
    """
    try:
        return _copy_json_value(value)
    except RecursionError:
        # Either contains itself, which deepcopy can handle, or is too deeply nested to be copied
        try:
            return copy.deepcopy(value)
        except Exception:
            return value


def _hash_value(value):
    """
    Get a hash for any field value, including types that are normally not hashable. Values that
    are equal always have the same hash, e.g. 1 and 1.0, or dicts with the same items in a
    different order.
    """
    if isinstance(value, bytearray):
        return hash(bytes(value))

    # Includes ListField, which can be equal to a regular list
    if isinstance(value, MutableSequence):
        return hash(("list", tuple(_hash_value(v) for v in value)))

    if isinstance(value, tuple):
        return hash(("tuple", tuple(_hash_value(v) for v in value)))

    if isinstance(value, Mapping):
        return hash(("dict", frozenset((k, _hash_value(value[k])) for k in value)))

    if isinstance(value, Set):
        return hash(frozenset(value))

    try:
        return hash(value)
    except TypeError:
        # Nothing is known about how this value is compared, so the only safe option is to use
        # the same hash for all of them. Objects can still be distinguished by their other fields.
        return 0


def _obj_to_dict(obj, only=[], ignore=[]):
    """
    Serialize an object instance to a dict
    :param parent_obj: Versioned object to convert to dict
    :param list only: List of 'only' names
    :param list ignore: List of 'ignore' names
    """
    _check_filters(only, ignore)
    _check_filter_names(obj, only or ignore)

    ret = {}
    for field in _walk_obj_attrs(obj, only, ignore):
        if hasattr(field.value, 'to_dict'):
            field.value = field.value.to_dict()

        ret = field.set_dict_field(ret)

    return ret
