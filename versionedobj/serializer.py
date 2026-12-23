import os
import functools
from collections.abc import Mapping
import inspect
import json
from json.decoder import JSONDecodeError

from versionedobj.object import VersionedObject, CustomValue
from versionedobj.utils import _ObjField, _walk_obj_attrs, _is_instance_field, _field_should_be_skipped, _obj_to_dict, _copy_value
from versionedobj.exceptions import InvalidFilterError, LoadObjectError, MigrationError, InputValidationError, InvalidVersionAttributeError


def _check_dict(attrs):
    if not isinstance(attrs, Mapping):
        raise InputValidationError(f"Expected a dict, got {type(attrs).__name__}")


def _walk_dict_attrs(obj, parent_attrs, only=[], ignore=[]):
    """
    Walk all fields (including nested fields) in a versioned object as a dict, and
    generate an _ObjField instance for each field

    :param obj: Versioned object that the dict represents
    :param parent_attrs: Dict to walk
    :param list only: List of 'only' names
    :param list ignore: List of 'ignore' names

    :raises versionedobj.exceptions.InputValidationError: if the dict contains a name that\
        is not a field in the versioned object, and is not filtered out
    """
    attrs_stack = [(None, [], obj, parent_attrs)]

    while attrs_stack:
        fieldname, parents, parent_obj, attrs = attrs_stack.pop(0)

        for n in attrs:
            if not isinstance(n, str):
                raise InputValidationError(f"Attribute names must be strings, got {n!r}")

            p = parents if fieldname is None else parents + [fieldname]
            value = attrs[n]
            field = _ObjField(p, n, value)
            skipped = _field_should_be_skipped(field.dot_name(), only, ignore)

            if not _is_instance_field(parent_obj, n):
                # Not a field in the object, this is OK if it is filtered out
                if skipped:
                    continue

                raise InputValidationError(f"Unrecognized attribute name '{field.dot_name()}' in dict")

            field_value = parent_obj.__dict__[n]
            if (isinstance(field_value, VersionedObject) and isinstance(value, Mapping)):
                attrs_stack.append((n, p, field_value, value))
            elif not skipped:
                yield field


class Serializer(object):
    """
    Class for serializing/deserializing any VersionedObject types
    """
    def __init__(self, obj=None):
        self.obj = obj

    def to_dict(self, obj=None, only=[], ignore=[]):
        """
        Convert object to a dict, suitable for passing to the json library. Changing the dict
        does not affect the object.

        :param obj: VersionedObject instance to convert
        :param list only: Whitelist of field names to serialize (cannot be used with blacklist)
        :param list ignore: Blacklist of field names to ignore (cannot be used with whitelist)

        :return: object data as a dict
        :rtype: dict
        """
        return _copy_value(_obj_to_dict(obj if obj is not None else self.obj, only, ignore))

    def validate_dict(self, attrs, obj=None, only=[], ignore=[]):
        """
        Validate a versioned object in dict form, including the items in any ListField. List
        items with an older version are migrated before they are validated (this does not change
        the dict).

        :param dict attrs: dict to validate
        :param obj: VersionedObject instance you want to validate the dict against. If unset,\
                    object passed to __init__ will be used instead
        :param list only: Whitelist of attribute names to validate (cannot be used with 'ignore')
        :param list ignore: Blacklist of attribute names to exclude from validation (cannot be used with 'only')

        :raises versionedobj.exceptions.InputValidationError: if the dict contains\
            fields that are not found in this object, or if the dict is missing\
            fields that are found in this object, or if a ListField contains invalid items.

        :raises versionedobj.exceptions.InvalidFilterError: if both 'only' and 'ignore' are provided.
        """
        if only and ignore:
            raise InvalidFilterError("Cannot use both 'only' and 'ignore'")

        _check_dict(attrs)

        obj = obj if obj is not None else self.obj
        self._validate_names(attrs, obj, only, ignore)

        for field in _walk_dict_attrs(obj, attrs, only, ignore):
            val = field.get_obj_field(obj)
            if isinstance(val, CustomValue):
                try:
                    val._vobj__prepare_load(field.value)
                except LoadObjectError as e:
                    raise InputValidationError(str(e)) from e

    def _validate_names(self, attrs, obj, only, ignore):
        """
        Check that the field names in a dict match the field names in a versioned object. This
        does not check the contents of ListFields.
        """
        # Create a map of all object attribute names, to track which attributes have
        # also been seen in the dict
        obj_attrs_loaded = {}
        for field in _walk_obj_attrs(obj, only, ignore):
            dotname = field.dot_name()
            if 'version' == dotname:
                continue

            obj_attrs_loaded[dotname] = False

        # Now, walk through all attributes in the dict
        for field in _walk_dict_attrs(obj, attrs, only, ignore):
            dotname = field.dot_name()

            if 'version' == dotname:
                continue

            if dotname not in obj_attrs_loaded:
                # The name is valid, but there is a single value instead of a nested object
                raise InputValidationError(f"Expected a dict for nested object '{dotname}', "
                                           f"got {type(field.value).__name__}")

            obj_attrs_loaded[dotname] = True

        # See if any fields were missing from the dict
        missing = []
        for n in obj_attrs_loaded:
            if not obj_attrs_loaded[n]:
                missing.append(n)

        if missing:
            raise InputValidationError(f"Attributes missing from dict: {','.join(missing)}")

    def from_dict(self, attrs, obj=None, validate=True, only=[], ignore=[]):
        """
        Populate instance attributes of a VersionedObject instance, with object data from a dict.
        The values are copied, so changing the object does not affect the dict.

        :param dict attrs: dict containing object data
        :param obj: VersionedObject instance to populate. If unset,\
                    object passed to __init__ will be used instead
        :param bool validate: If false, pre-validation will be skipped for the input data.\
            This may be useful if you want to load a partial object that is missing some fields,\
            and don't want to mess with filtering. Unrecognized field names are still rejected.
        :param list only: Whitelist of field names to load (cannot be used with blacklist)
        :param list ignore: Blacklist of field names to ignore (cannot be used with whitelist)

        :raises versionedobj.exceptions.InputValidationError: if validation of input data fails, or if the\
            input data is not a dict.
        :raises versionedobj.exceptions.InvalidFilterError: if both 'only' and 'ignore' are provided.
        :raises versionedobj.exceptions.MigrationError: if the data has a different version, and cannot be\
            migrated to the current version. The object is not changed in this case.

        :return: MigrationResult object describing the object migration that was peformed, or\
            None if no object migrations were required
        :rtype: MigrationResult
        """
        if only and ignore:
            raise InvalidFilterError("Cannot use both 'only' and 'ignore'")

        _check_dict(attrs)

        obj = obj if obj is not None else self.obj

        version = obj.__dict__.get('version', None)
        migration_result, attrs = obj._vobj__migrate(version, attrs)
        if (migration_result is not None) and (not migration_result.success):
            raise MigrationError(f"Unable to migrate {obj.__class__.__name__} from version "
                                 f"{migration_result.old_version} to {migration_result.target_version} "
                                 f"(reached {migration_result.version_reached})", migration_result)

        if validate:
            # Items in ListFields are validated below, when preparing to load them
            self._validate_names(attrs, obj, only, ignore)

        # Exclude version field, without modifying the caller's dict
        attrs = {n: attrs[n] for n in attrs if n != 'version'}

        # Walk the whole dict before changing the object, so that nothing is loaded if the dict
        # contains invalid list items, or unrecognized names (these are always rejected, even
        # without validation)
        custom_values = []
        load_funcs = []
        for field in _walk_dict_attrs(obj, attrs, only, ignore):
            val = field.get_obj_field(obj)
            if isinstance(val, CustomValue):
                load_func = val._vobj__prepare_load(field.value)
                if load_func is None:
                    custom_values.append((val, _copy_value(field.value)))
                else:
                    load_funcs.append(load_func)
            else:
                field.value = _copy_value(field.value)
                load_funcs.append(functools.partial(field.set_obj_field, obj))

        # User-defined from_dict methods might fail, so call them before changing anything else
        for val, value in custom_values:
            val.from_dict(value)

        for load_func in load_funcs:
            load_func()

        return migration_result

    def to_json(self, obj=None, indent=None, only=[], ignore=[]):
        """
        Generate a JSON string containing all data from a VersionedObject instance

        :param int indent: Indentation level to use, in columns. If None, everything will be on one line.
        :param obj: VersionedObject instance to serialize. If unset, object passed to __init__\
                    will be used instead
        :param list only: Whitelist of field names to serialize (cannot be used with blacklist)
        :param list ignore: Blacklist of field names to ignore (cannot be used with whitelist)

        :return: Object data as a JSON string
        :rtype: str
        """
        return json.dumps(self.to_dict(obj, only, ignore), indent=indent)

    def from_json(self, jsonstr, obj=None, validate=True, only=[], ignore=[]):
        """
        Populate instance attributes of a VersionedObject instance with object data from a JSON string.

        :param str jsonstr: JSON string to load
        :param obj: VersionedObject instance to populate. If unset, object passed to __init__\
            will be used instead
        :param bool validate: If false, pre-validation will be skipped for the input data.\
            This may be useful if you want to load a partial object that is missing some fields,\
            and don't want to mess with filtering. Unrecognized field names are still rejected.
        :param list only: Whitelist of field names to load (cannot be used with blacklist)
        :param list ignore: Blacklist of field names to ignore (cannot be used with whitelist)

        :raises versionedobj.exceptions.InputValidationError: if validation of input data fails, or if the\
            input data is not a dict.
        :raises versionedobj.exceptions.LoadObjectError: if JSON parsing fails
        :raises versionedobj.exceptions.InvalidFilterError: if both 'only' and 'ignore' are provided.
        :raises versionedobj.exceptions.MigrationError: if the data has a different version, and cannot be\
            migrated to the current version. The object is not changed in this case.

        :return: MigrationResult object describing the object migration that was peformed, or\
            None if no object migrations were required
        :rtype: MigrationResult
        """
        try:
            d = json.loads(jsonstr)
        except JSONDecodeError:
            raise LoadObjectError("JSON decode failure")

        return self.from_dict(d, obj, validate, only, ignore)

    def to_file(self, filename, obj=None, indent=None, only=[], ignore=[]):
        """
        Save VersionedObject instance data to a JSON file

        :param str filename: Name of file to write
        :param obj: VersionedObject instance to serialize. If unset, object passed to __init__\
            will be used instead.
        :param int indent: Indentation level to use, in columns. If None, everything will be on one line.
        :param list only: Whitelist of field names to serialize (cannot be used with blacklist)
        :param list ignore: Blacklist of field names to ignore (cannot be used with whitelist)
        """
        # Serialize before opening the file, since opening it erases the existing contents
        jsonstr = self.to_json(obj, indent, only, ignore)

        with open(filename, 'w') as fh:
            fh.write(jsonstr)

    def from_file(self, filename, obj=None, validate=True, only=[], ignore=[]):
        """
        Populate instance attributes of a VersionedObject instance with object data from a JSON file.

        :param str filename: Name of file to load
        :param obj: VersionedObject instance to populate. If unset, object passed to __init__ will\
            be used instead
        :param bool validate: If false, pre-validation will be skipped for the input data.\
            This may be useful if you want to load a partial object that is missing some fields,\
            and don't want to mess with filtering. Unrecognized field names are still rejected.
        :param list only: Whitelist of field names to load (cannot be used with blacklist)
        :param list ignore: Blacklist of field names to ignore (cannot be used with whitelist)

        :raises versionedobj.exceptions.InputValidationError: if validation of input data fails, or if the\
            input data is not a dict.
        :raises versionedobj.exceptions.LoadObjectError: if JSON parsing fails
        :raises versionedobj.exceptions.InvalidFilterError: if both 'only' and 'ignore' are provided.
        :raises versionedobj.exceptions.MigrationError: if the data has a different version, and cannot be\
            migrated to the current version. The object is not changed in this case.

        :return: MigrationResult object describing the object migration that was peformed, or\
            None if no object migrations were required
        :rtype: MigrationResult
        """
        with open(filename, 'r') as fh:
            return self.from_json(fh.read(), obj, validate, only, ignore)

    def reset_to_defaults(self, obj=None):
        """
        Resets instance attribute values of a VersionedObject instance back to the
        default values defined in the matching class attributes.

        :param obj: VersionedObject instance to reset. If unset, object passed to __init__\
            will be used instead
        """
        obj = obj if obj is not None else self.obj
        obj._vobj__populate_instance()


class FileLoader(object):
    """
    Context manager for modifying object data saved to a JSON file. Deserializes
    the object on entry, if it exists, allowing you to modify the deserialized object, and
    serializes the changed object data back to the same file on exit. If an exception is
    raised inside the 'with' block, then nothing is saved, and the file is not modified.

    :raises versionedobj.exceptions.LoadObjectError: on entry, if the file contains invalid JSON.\
        The file is not modified in this case.
    :raises versionedobj.exceptions.MigrationError: on entry, if the saved object could not be\
        migrated to the current version. The file is not modified in this case.
    """
    def __init__(self, instance_or_class, filename):
        if isinstance(instance_or_class, VersionedObject):
            self.obj = instance_or_class
        elif inspect.isclass(instance_or_class) and issubclass(instance_or_class, VersionedObject):
            self.obj = instance_or_class()
        else:
            raise ValueError("First argument must be a VersionedObject instance or class object")

        self.filename = filename
        self.serializer = Serializer(self.obj)

    def __enter__(self):
        if os.path.isfile(self.filename):
            self.serializer.from_file(self.filename)

        return self.obj

    def __exit__(self, exc_type, exc_value, exc_traceback):
        # Don't save partial changes if the body of the 'with' statement was interrupted
        if exc_type is None:
            self.serializer.to_file(self.filename)
