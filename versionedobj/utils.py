import copy
from collections.abc import Mapping, MutableSequence, Set

from versionedobj.exceptions import InvalidFilterError


# Types that never need to be copied, and never contain other values
_SIMPLE_TYPES = frozenset((str, int, float, bool, type(None)))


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


def _is_internal_name(name):
    return name.startswith('__') or name.startswith('_vobj__')


class _ClassInfo(object):
    """
    Information about a VersionedObject class that is needed for every instance, and is slow
    to collect. Use _get_class_info to get an instance of this class.
    """

    # Incremented whenever any VersionedObject class is changed, since this can also affect
    # classes that inherit from it
    current_revision = 0

    def __init__(self, cls):
        self.revision = _ClassInfo.current_revision

        # Names of methods, properties and other descriptors, which are never fields
        self.non_fields = set()
        for c in cls.__mro__:
            for n, val in c.__dict__.items():
                if hasattr(type(val), '__get__') and hasattr(type(getattr(cls, n, None)), '__get__'):
                    self.non_fields.add(n)

        # List of functions/values used to create instances, set when the first one is created
        self.defaults = None

        # Changes to other types of classes don't increment the revision, so save their current
        # attributes. The values are also saved, so that their IDs can't be re-used.
        self.other_classes = [(c, list(c.__dict__.values()), self._get_attr_ids(c)) for c in cls.__mro__
                              if c is not object and not isinstance(c, type(_ObjField.obj_class))]

    @staticmethod
    def _get_attr_ids(cls):
        return tuple(cls.__dict__), tuple(map(id, cls.__dict__.values()))

    def is_valid(self):
        if self.revision != _ClassInfo.current_revision:
            return False

        for c, _, attr_ids in self.other_classes:
            if self._get_attr_ids(c) != attr_ids:
                return False

        return True


def _get_class_info(cls):
    info = cls.__dict__.get('_vobj__class_info')
    if info is None or not info.is_valid():
        info = _ClassInfo(cls)
        # Bypass __setattr__ in the metaclass, because it increments the revision
        type.__setattr__(cls, '_vobj__class_info', info)

    return info


def _is_instance_field(obj, name):
    """
    Check if a name is the name of a field in a versioned object instance. This is not the case
    for methods, or for internal attributes like __dict__. It is also not the case for instance
    attributes that belong to a descriptor in the class, e.g. functools.cached_property.
    """
    return (name in obj.__dict__ and not _is_internal_name(name)
            and name not in _get_class_info(type(obj)).non_fields)


def _get_instance_fields(obj):
    """
    Get a dict containing the names and values of all fields that are directly inside a versioned
    object instance. This is the same as checking all attributes with _is_instance_field, but faster.
    """
    non_fields = _get_class_info(type(obj)).non_fields
    return {n: v for n, v in obj.__dict__.items()
            if n not in non_fields and not (n[:1] == '_' and _is_internal_name(n))}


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

        p = parents if fieldname is None else parents + [fieldname]
        for n, value in _get_instance_fields(obj).items():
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
    if cls in _SIMPLE_TYPES:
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


def _nested_to_dict(obj, copy_values):
    """
    Serialize all fields in an object instance to a dict. This does the same thing as _obj_to_dict
    without any filters, but a lot faster, because the full names of fields are not needed.

    :return: tuple containing the dict, and the number of nesting levels above the first value\
        that is not a nested object (None if there are no values)
    """
    ret = {}
    nested_objs = []
    for n, value in _get_instance_fields(obj).items():
        if type(value) in _SIMPLE_TYPES:
            ret[n] = value
        elif isinstance(value, _ObjField.obj_class):
            nested_objs.append((n, value))
        elif hasattr(value, '_vobj__to_dict'):
            ret[n] = value._vobj__to_dict(copy_values)
        else:
            if hasattr(value, 'to_dict'):
                value = value.to_dict()

            ret[n] = _copy_value(value) if copy_values else value

    if not nested_objs:
        return ret, 0 if ret else None

    level = 0 if ret else None
    nested_dicts = []
    for n, value in nested_objs:
        attrs, nested_level = _nested_to_dict(value, copy_values)
        if nested_level is not None:
            nested_dicts.append((nested_level + 1, n, attrs))

    # Use the same order as _obj_to_dict, which goes through all fields one level at a time
    nested_dicts.sort(key=lambda d: d[0])
    for _, n, attrs in nested_dicts:
        ret[n] = attrs

    if level is None and nested_dicts:
        level = nested_dicts[0][0]

    return ret, level


def _obj_to_dict(obj, only=[], ignore=[], copy_values=False):
    """
    Serialize an object instance to a dict
    :param parent_obj: Versioned object to convert to dict
    :param list only: List of 'only' names
    :param list ignore: List of 'ignore' names
    :param bool copy_values: If False, then the dict might contain the same lists/dicts as the object
    """
    _check_filters(only, ignore)
    if not only and not ignore:
        try:
            return _nested_to_dict(obj, copy_values)[0]
        except RecursionError:
            # Too many nesting levels, the general method below doesn't have this problem
            pass

    _check_filter_names(obj, only or ignore)

    ret = {}
    for field in _walk_obj_attrs(obj, only, ignore):
        value = field.value
        if hasattr(value, 'to_dict'):
            value = value.to_dict()

        field.value = _copy_value(value) if copy_values else value
        ret = field.set_dict_field(ret)

    return ret
