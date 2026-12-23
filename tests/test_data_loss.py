import copy
import json
import os
import tempfile
from unittest import TestCase

from versionedobj import (VersionedObject, Serializer, FileLoader, ListField, LoadObjectError,
                          InputValidationError, migration)


class TestDataLoss(TestCase):
    """
    Regression tests for bugs that caused saved or caller-owned data to be lost
    """
    def setUp(self):
        tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(tempdir.cleanup)
        self.filename = os.path.join(tempdir.name, "test_file.json")

    def _write(self, text):
        with open(self.filename, 'w') as fh:
            fh.write(text)

    def _read(self):
        with open(self.filename, 'r') as fh:
            return fh.read()

    def test_file_loader_failed_migration_preserves_file(self):
        """
        Tests that FileLoader raises an exception, and does not change the file, when
        the saved object cannot be migrated
        """
        class TestConfig(VersionedObject):
            version = "2"
            val = "default"

        saved = json.dumps({"version": "1", "val": "precious"})
        self._write(saved)

        with self.assertRaises(LoadObjectError):
            with FileLoader(TestConfig, self.filename):
                self.fail("body should not be executed")

        self.assertEqual(saved, self._read())

    def test_file_loader_successful_migration(self):
        """
        Tests that FileLoader still loads and saves an object that can be migrated
        """
        class TestConfig(VersionedObject):
            version = "2"
            val = "default"

        @migration(TestConfig, "1", "2")
        def migrate_1_to_2(attrs):
            attrs["val"] = attrs.pop("old_val")
            return attrs

        self._write(json.dumps({"version": "1", "old_val": "precious"}))

        with FileLoader(TestConfig, self.filename) as obj:
            self.assertEqual("precious", obj.val)

        self.assertEqual({"version": "2", "val": "precious"}, json.loads(self._read()))

    def test_list_field_failed_item_migration(self):
        """
        Tests that a ListField raises an exception, and keeps its existing items, when
        an item cannot be migrated
        """
        class Item(VersionedObject):
            version = "2"
            val = "default"

        class TestConfig(VersionedObject):
            items = ListField(Item)

        cfg = TestConfig()
        cfg.items.append(Item(initial_values={"val": "existing"}))

        data = {"items": [{"version": "2", "val": "ok"}, {"version": "1", "val": "precious"}]}
        self.assertRaises(LoadObjectError, Serializer(cfg).from_dict, data)
        self.assertEqual(["existing"], [i.val for i in cfg.items])

    def test_list_field_successful_item_migration(self):
        """
        Tests that ListField items which can be migrated are still loaded
        """
        class Item(VersionedObject):
            version = "2"
            val = "default"

        @migration(Item, "1", "2")
        def migrate_1_to_2(attrs):
            attrs["val"] = attrs.pop("old_val")
            return attrs

        class TestConfig(VersionedObject):
            items = ListField(Item)

        cfg = TestConfig()
        Serializer(cfg).from_dict({"items": [{"version": "1", "old_val": "precious"}]})
        self.assertEqual(["precious"], [i.val for i in cfg.items])

    def test_list_field_invalid_item_preserves_existing_items(self):
        """
        Tests that a ListField keeps its existing items when a new item fails validation
        """
        class Item(VersionedObject):
            val = 0

        items = ListField([Item(initial_values={"val": 7})])
        self.assertRaises(InputValidationError, items.from_dict, [{"val": 1}, {"bogus": 1}])
        self.assertEqual([7], [i.val for i in items])

    def test_to_file_serialization_failure_preserves_file(self):
        """
        Tests that to_file does not change an existing file when serialization fails
        """
        class TestConfig(VersionedObject):
            val = 1

        cfg = TestConfig()
        ser = Serializer(cfg)
        ser.to_file(self.filename)
        saved = self._read()

        cfg.val = {1, 2}  # Sets are not JSON serializable
        self.assertRaises(TypeError, ser.to_file, self.filename)
        self.assertEqual(saved, self._read())

    def test_from_dict_same_dict_twice(self):
        """
        Tests that from_dict does not modify the input, so that the same dict can be loaded again
        """
        class TestConfig(VersionedObject):
            version = "1"
            val = 1

        data = {"version": "1", "val": 5}
        ser = Serializer()

        for _ in range(2):
            cfg = TestConfig()
            self.assertIsNone(ser.from_dict(data, cfg))
            self.assertEqual(5, cfg.val)
            self.assertEqual("1", cfg.version)

        self.assertEqual({"version": "1", "val": 5}, data)

    def test_from_dict_migration_does_not_modify_input(self):
        """
        Tests that changes made by migration functions, including to nested data, do
        not affect the input dict
        """
        class NestedConfig(VersionedObject):
            new_val = 1

        class TestConfig(VersionedObject):
            version = "2"
            nested = NestedConfig

        @migration(TestConfig, "1", "2")
        def migrate_1_to_2(attrs):
            attrs["nested"]["new_val"] = attrs["nested"].pop("old_val")
            return attrs

        data = {"version": "1", "nested": {"old_val": 5}}
        original = copy.deepcopy(data)
        ser = Serializer()

        for _ in range(2):
            cfg = TestConfig()
            self.assertTrue(ser.from_dict(data, cfg).success)
            self.assertEqual(5, cfg.nested.new_val)
            self.assertEqual(original, data)

    def test_file_loader_exception_preserves_file(self):
        """
        Tests that FileLoader does not save partial changes, or hide the exception, when
        an exception is raised inside the 'with' block
        """
        class TestConfig(VersionedObject):
            val1 = 1
            val2 = 2

        saved = json.dumps({"val1": 10, "val2": 20})
        self._write(saved)

        with self.assertRaises(RuntimeError):
            with FileLoader(TestConfig, self.filename) as obj:
                obj.val1 = 99
                raise RuntimeError()

        self.assertEqual(saved, self._read())

    def test_file_loader_exception_does_not_create_file(self):
        """
        Tests that FileLoader does not create a new file when an exception is raised
        inside the 'with' block
        """
        class TestConfig(VersionedObject):
            val = 1

        with self.assertRaises(RuntimeError):
            with FileLoader(TestConfig, self.filename):
                raise RuntimeError()

        self.assertFalse(os.path.exists(self.filename))
