import os
import copy
import inspect
import json
import shutil
import uuid
from collections.abc import Mapping

from versionedobj.object import VersionedObject, CustomValue
from versionedobj.utils import (_ObjField, _walk_obj_attrs, _is_instance_field, _field_should_be_skipped, _obj_to_dict,
                                _copy_value, _check_filters, _get_instance_fields, _SIMPLE_TYPES)
from versionedobj.exceptions import LoadObjectError, MigrationError, InputValidationError


def _check_dict(attrs):
    if not isinstance(attrs, Mapping):
        raise InputValidationError(f"Expected a dict, got {type(attrs).__name__}")


def _write_new_file(path, text):
    """
    Write a file by creating a new file, and then replacing the original file with it. The
    original file is not changed at all until the new file has been completely written.

    :return: False if the original file can't be replaced safely, in which case nothing was changed
    """
    temp_path = f"{path}.{uuid.uuid4().hex}.tmp"
    old_stat = os.stat(path) if os.path.exists(path) else None

    if old_stat is not None and (not os.path.isfile(path) or old_stat.st_nlink > 1 or not os.access(path, os.W_OK)):
        # Special files and hard links can't be replaced, and read-only files should not be
        return False

    try:
        fh = open(temp_path, 'x', encoding='utf-8')
    except OSError:
        # Not allowed to create files in this directory, or the file name is too long
        return False

    try:
        with fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())

        if old_stat is not None:
            try:
                new_stat = os.stat(temp_path)
                if (old_stat.st_uid, old_stat.st_gid) != (new_stat.st_uid, new_stat.st_gid):
                    os.chown(temp_path, old_stat.st_uid, old_stat.st_gid)

                shutil.copymode(path, temp_path)
            except OSError:
                # Can't keep the same owner and permissions
                return False

        try:
            os.replace(temp_path, path)
        except PermissionError:
            # Windows does not allow this if the file is open in another program
            return False

        return True
    finally:
        if os.path.exists(temp_path):
            os.remove(temp_path)


def _write_file(filename, text):
    # Integer file descriptors are also supported by open(), these can only be written directly
    if isinstance(filename, int) or not _write_new_file(os.path.realpath(os.fsdecode(filename)), text):
        with open(filename, 'w', encoding='utf-8') as fh:
            fh.write(text)


def _is_filter_inside(dotname, names):
    """
    Check if any names in an 'only' or 'ignore' list are inside the given nested object
    """
    return any(n.startswith(dotname + '.') for n in names)


class _LoadPlan(object):
    """
    Everything that needs to be done to load data into an object, after checking all of the data
    """
    def __init__(self):
        self.values = []         # (object, field name, new value)
        self.custom_values = []  # (object, field name, CustomValue instance, data)
        self.load_funcs = []     # Functions to call, which cannot fail


def _walk_dict_attrs(obj, parent_attrs, only=[], ignore=[]):
    """
    Walk all fields (including nested fields) in a versioned object as a dict, and
    generate an _ObjField instance for each field. If the dict contains data for a nested object
    that is currently set to None, then a new nested object is created, and an _ObjField for the
    object itself is generated before the fields inside it.

    :param obj: Versioned object that the dict represents
    :param parent_attrs: Dict to walk
    :param list only: List of 'only' names
    :param list ignore: List of 'ignore' names

    :raises versionedobj.exceptions.InputValidationError: if the dict contains a name that\
        is not a field in the versioned object, and is not filtered out
    """
    attrs_stack = [([], obj, parent_attrs)]

    while attrs_stack:
        parents, parent_obj, attrs = attrs_stack.pop(0)

        for n in attrs:
            if not isinstance(n, str):
                raise InputValidationError(f"Attribute names must be strings, got {n!r}")

            value = attrs[n]
            field = _ObjField(parents, n, value, parent_obj)
            dotname = field.dot_name()
            skipped = _field_should_be_skipped(dotname, only, ignore)

            if not _is_instance_field(parent_obj, n):
                # Not a field in the object, this is OK if it is filtered out
                if skipped:
                    continue

                raise InputValidationError(f"Unrecognized attribute name '{dotname}' in dict")

            nested_obj = parent_obj.__dict__[n]
            if not isinstance(nested_obj, VersionedObject):
                nested_obj = None

            if isinstance(value, Mapping):
                if nested_obj is None and (not skipped or _is_filter_inside(dotname, only)):
                    nested_obj = parent_obj._vobj__create_nested(n)
                    if nested_obj is not None:
                        yield _ObjField(parents, n, nested_obj, parent_obj, is_new_object=True)

                if nested_obj is not None:
                    attrs_stack.append((parents + [n], nested_obj, value))
                    continue

            elif value is None and nested_obj is not None and _is_filter_inside(dotname, ignore):
                # Replacing the object would also change the ignored values
                raise InputValidationError(f"Expected a dict for nested object '{dotname}', got NoneType")

            if not skipped:
                yield field


class Serializer(object):
    """
    Class for serializing/deserializing any VersionedObject types
    """
    def __init__(self, obj=None):
        """
        :param obj: VersionedObject instance to use for all methods, if no other instance is provided
        :raises ValueError: if obj is not a VersionedObject instance
        """
        self.obj = obj
        if obj is not None:
            self._get_obj(obj)

    def _get_obj(self, obj):
        obj = obj if obj is not None else self.obj

        if obj is None:
            raise ValueError("No object provided, pass a VersionedObject instance to this method, or to Serializer()")

        if inspect.isclass(obj):
            raise ValueError(f"Expected a VersionedObject instance, got the class {obj.__name__}. "
                             f"Use {obj.__name__}() to create an instance")

        if not isinstance(obj, VersionedObject):
            raise ValueError(f"Expected a VersionedObject instance, got {type(obj).__name__}")

        return obj

    def _migrate(self, attrs, obj):
        version = obj.__dict__.get('version', None)
        result, attrs = obj._vobj__migrate(version, attrs)
        if (result is not None) and (not result.success):
            raise MigrationError(f"Unable to migrate {obj.__class__.__name__} from version {result.old_version} "
                                 f"to {result.target_version} (reached {result.version_reached})", result)

        return result, attrs

    def to_dict(self, obj=None, only=[], ignore=[]):
        """
        Convert object to a dict, suitable for passing to the json library. Changing the dict
        does not affect the object.

        :param obj: VersionedObject instance to convert
        :param list only: Whitelist of field names to serialize (cannot be used with blacklist)
        :param list ignore: Blacklist of field names to ignore (cannot be used with whitelist)

        :raises versionedobj.exceptions.InvalidFilterError: if both 'only' and 'ignore' are provided, or\
            if they contain names that are not fields in the object

        :return: object data as a dict
        :rtype: dict
        """
        return _obj_to_dict(self._get_obj(obj), only, ignore, copy_values=True)

    def validate_dict(self, attrs, obj=None, only=[], ignore=[]):
        """
        Validate a versioned object in dict form, including the items in any ListField. Data
        with a different version is migrated before it is validated (this does not change the dict).

        :param dict attrs: dict to validate
        :param obj: VersionedObject instance you want to validate the dict against. If unset,\
                    object passed to __init__ will be used instead
        :param list only: Whitelist of attribute names to validate (cannot be used with 'ignore')
        :param list ignore: Blacklist of attribute names to exclude from validation (cannot be used with 'only')

        :raises versionedobj.exceptions.InputValidationError: if the dict contains\
            fields that are not found in this object, or if the dict is missing\
            fields that are found in this object, or if a ListField contains invalid items,\
            or if the data can't be migrated to the current version.

        :raises versionedobj.exceptions.InvalidFilterError: if both 'only' and 'ignore' are provided.
        """
        _check_filters(only, ignore)
        _check_dict(attrs)
        obj = self._get_obj(obj)

        try:
            _, attrs = self._migrate(attrs, obj)
            self._plan_load(attrs, obj, True, only, ignore, copy_values=False)
        except MigrationError as e:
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

            if field.is_new_object:
                # The object doesn't contain these fields yet
                obj_attrs_loaded.pop(dotname, None)
                for f in _walk_obj_attrs(field.value):
                    nested_dotname = f"{dotname}.{f.dot_name()}"
                    if not _field_should_be_skipped(nested_dotname, only, ignore):
                        obj_attrs_loaded[nested_dotname] = False

                continue

            if field.value is None and isinstance(field.parent_obj.__dict__[field.fieldname], VersionedObject):
                # Nested object is None in the dict, so none of the fields inside it are expected
                for n in obj_attrs_loaded:
                    if n.startswith(dotname + '.'):
                        obj_attrs_loaded[n] = True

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
        _check_filters(only, ignore)
        _check_dict(attrs)
        obj = self._get_obj(obj)
        return self._load(attrs, obj, validate, only, ignore)

    def _load(self, attrs, obj, validate=True, only=[], ignore=[], copy_values=True):
        migration_result, attrs = self._migrate(attrs, obj)
        if migration_result is not None:
            # Migration functions might add values that are also used somewhere else
            copy_values = True

        # Everything is checked before changing the object, so that nothing is loaded if the dict
        # contains invalid list items, or unrecognized names (these are always rejected, even
        # without validation)
        plan = self._plan_load(attrs, obj, validate, only, ignore, copy_values)

        # User-defined from_dict methods might fail, so call them before changing anything else
        self._load_custom_values(plan.custom_values, copy_values)

        for parent_obj, name, value in plan.values:
            setattr(parent_obj, name, value)

        for load_func in plan.load_funcs:
            load_func()

        return migration_result

    def _plan_load(self, attrs, obj, validate, only, ignore, copy_values):
        plan = None
        if not only and not ignore:
            plan = self._plan_load_unfiltered(attrs, obj, validate, copy_values)

        if plan is None:
            if validate:
                self._validate_names(attrs, obj, only, ignore)

            plan = _LoadPlan()
            attrs = {n: attrs[n] for n in attrs if n != 'version'}

            for field in _walk_dict_attrs(obj, attrs, only, ignore):
                val = field.parent_obj.__dict__[field.fieldname]
                if isinstance(val, CustomValue):
                    plan.custom_values.append((field.parent_obj, field.fieldname, val, field.value))
                else:
                    value = _copy_value(field.value) if copy_values and not field.is_new_object else field.value
                    plan.values.append((field.parent_obj, field.fieldname, value))

        # Check the contents of ListFields after all names have been checked
        custom_values = plan.custom_values
        plan.custom_values = []
        for custom_value in custom_values:
            load_func = custom_value[2]._vobj__prepare_load(custom_value[3], copy_values)
            if load_func is None:
                plan.custom_values.append(custom_value)
            else:
                plan.load_funcs.append(load_func)

        return plan

    def _plan_load_unfiltered(self, attrs, obj, validate, copy_values):
        """
        Check data and create a _LoadPlan in a single pass. This is a lot faster than the general
        method in _plan_load, because the full names of fields are not needed.

        :return: _LoadPlan instance, or None if there might be anything wrong with the data. The\
            general method must be used in this case, which also provides the error messages.
        """
        plan = _LoadPlan()
        stack = [(obj, attrs)]

        while stack:
            parent_obj, attrs = stack.pop(0)
            fields = _get_instance_fields(parent_obj)
            num_missing = len(fields) - len(attrs)

            if parent_obj is obj:
                # Not loaded, and doesn't have to be in the dict
                num_missing += ('version' in attrs) - ('version' in fields)

            if validate and num_missing != 0:
                return None

            for n in attrs:
                if n == 'version' and parent_obj is obj:
                    continue

                if n not in fields:
                    return None

                value = attrs[n]
                old_value = fields[n]
                is_simple = type(value) in _SIMPLE_TYPES

                if type(old_value) in _SIMPLE_TYPES and is_simple:
                    plan.values.append((parent_obj, n, value))

                elif isinstance(old_value, CustomValue):
                    plan.custom_values.append((parent_obj, n, old_value, value))

                elif not is_simple and isinstance(value, Mapping):
                    nested_obj = old_value
                    if not isinstance(old_value, VersionedObject):
                        nested_obj = parent_obj._vobj__create_nested(n)
                        if nested_obj is not None:
                            plan.values.append((parent_obj, n, nested_obj))

                    if nested_obj is not None:
                        stack.append((nested_obj, value))
                    else:
                        plan.values.append((parent_obj, n, _copy_value(value) if copy_values else value))

                elif validate and value is not None and isinstance(old_value, VersionedObject):
                    return None

                else:
                    plan.values.append((parent_obj, n, _copy_value(value) if copy_values else value))

        return plan

    def _load_custom_values(self, custom_values, copy_values):
        backups = []
        try:
            for parent_obj, name, val, attrs in custom_values:
                try:
                    backups.append((parent_obj, name, copy.deepcopy(val)))
                except Exception:
                    # Can't be copied, so there is no way to restore it
                    pass

                val.from_dict(_copy_value(attrs) if copy_values else attrs)
        except BaseException:
            for parent_obj, name, backup in backups:
                setattr(parent_obj, name, backup)

            raise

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
        if type(self).to_dict is Serializer.to_dict:
            # No need to copy anything, since the dict is not used after this
            attrs = _obj_to_dict(self._get_obj(obj), only, ignore)
        else:
            attrs = self.to_dict(obj, only, ignore)

        return json.dumps(attrs, indent=indent)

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
        except (ValueError, RecursionError) as e:
            raise LoadObjectError(f"JSON decode failure: {e}") from e

        if type(self).from_dict is not Serializer.from_dict:
            return self.from_dict(d, obj, validate, only, ignore)

        # No need to copy anything, since the parsed data is not used by anything else
        _check_filters(only, ignore)
        _check_dict(d)
        return self._load(d, self._get_obj(obj), validate, only, ignore, copy_values=False)

    def to_file(self, filename, obj=None, indent=None, only=[], ignore=[]):
        """
        Save VersionedObject instance data to a JSON file. If the file already exists, then it is only
        replaced after the new data has been completely written, if possible.

        :param str filename: Name of file to write
        :param obj: VersionedObject instance to serialize. If unset, object passed to __init__\
            will be used instead.
        :param int indent: Indentation level to use, in columns. If None, everything will be on one line.
        :param list only: Whitelist of field names to serialize (cannot be used with blacklist)
        :param list ignore: Blacklist of field names to ignore (cannot be used with whitelist)
        """
        # Serialize before opening the file, since opening it erases the existing contents
        jsonstr = self.to_json(obj, indent, only, ignore)

        _write_file(filename, jsonstr)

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
        try:
            # Same as utf-8, except that it allows a byte order mark, which some programs add
            with open(filename, 'r', encoding='utf-8-sig') as fh:
                jsonstr = fh.read()
        except UnicodeDecodeError as e:
            raise LoadObjectError(f"File is not valid UTF-8: {e}") from e

        return self.from_json(jsonstr, obj, validate, only, ignore)

    def reset_to_defaults(self, obj=None):
        """
        Resets instance attribute values of a VersionedObject instance back to the
        default values defined in the matching class attributes.

        :param obj: VersionedObject instance to reset. If unset, object passed to __init__\
            will be used instead
        """
        obj = self._get_obj(obj)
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
    def __init__(self, instance_or_class, filename, indent=None):
        """
        :param instance_or_class: VersionedObject instance to use, or a class to create an instance of
        :param str filename: Name of file to load and save
        :param int indent: Indentation level to use when saving, in columns. If None, everything will\
            be on one line.
        """
        if isinstance(instance_or_class, VersionedObject):
            self.obj = instance_or_class
        elif inspect.isclass(instance_or_class) and issubclass(instance_or_class, VersionedObject):
            self.obj = instance_or_class()
        else:
            raise ValueError("First argument must be a VersionedObject instance or class object")

        self.filename = filename
        self.indent = indent
        self.serializer = Serializer(self.obj)

    def __enter__(self):
        if os.path.isfile(self.filename):
            self.serializer.from_file(self.filename)

        return self.obj

    def __exit__(self, exc_type, exc_value, exc_traceback):
        # Don't save partial changes if the body of the 'with' statement was interrupted
        if exc_type is None:
            self.serializer.to_file(self.filename, indent=self.indent)
