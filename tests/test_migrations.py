import itertools
import json
import os
import pickle
import tempfile
from unittest import TestCase

from versionedobj import (VersionedObject, Serializer, FileLoader, ListField, MigrationError, MigrationResult,
                          LoadObjectError, migration)


class TestMigrationOrder(TestCase):
    def _migrate(self, steps, from_version, to_version):
        """
        Add migrations for the given (from, to) steps, load an object with the given version,
        and return the MigrationResult (from the exception, if it fails) along with the steps that were performed
        """
        class TestConfig(VersionedObject):
            version = to_version
            val = 0

        performed = []

        def add_step(step):
            @migration(TestConfig, *step)
            def migrate(attrs):
                performed.append(step)
                return attrs

        for step in steps:
            add_step(step)

        cfg = TestConfig()
        try:
            result = Serializer(cfg).from_dict({"version": from_version, "val": 5})
            self.assertTrue(result.success)
        except MigrationError as e:
            result = e.result
            self.assertFalse(result.success)

        self.assertEqual(5 if result.success else 0, cfg.val)
        return result, performed

    def test_any_registration_order(self):
        """
        Tests that migrations are performed in version order, for all registration orders
        """
        steps = [(None, "1"), ("1", "2"), ("2", "3"), ("3", "4")]
        for order in itertools.permutations(steps):
            result, performed = self._migrate(order, None, "4")
            self.assertTrue(result.success)
            self.assertEqual("4", result.version_reached)
            self.assertEqual(steps, performed)

    def test_incomplete_path_any_registration_order(self):
        """
        Tests that the furthest version is reported when the target version cannot be reached
        """
        for order in itertools.permutations([("1", "2"), ("2", "3"), ("4", "5")]):
            result, performed = self._migrate(order, "1", "5")
            self.assertFalse(result.success)
            self.assertEqual("3", result.version_reached)
            self.assertEqual([("1", "2"), ("2", "3")], performed)

    def test_circular_migrations(self):
        """
        Tests that migrations which go back to an older version do not cause an infinite
        loop, or prevent the target version from being reached
        """
        for order in itertools.permutations([("2", "1"), ("1", "2"), ("2", "3")]):
            result, performed = self._migrate(order, "1", "3")
            self.assertTrue(result.success)
            self.assertEqual([("1", "2"), ("2", "3")], performed)

        result, _ = self._migrate([("1", "2"), ("2", "1")], "1", "3")
        self.assertFalse(result.success)
        self.assertEqual("2", result.version_reached)

    def test_multiple_paths(self):
        """
        Tests that dead ends are avoided, and that the migration added first is preferred
        when there are multiple ways to reach the target version
        """
        result, performed = self._migrate([("1", "x"), ("1", "2"), ("2", "3")], "1", "3")
        self.assertTrue(result.success)
        self.assertEqual([("1", "2"), ("2", "3")], performed)

        _, performed = self._migrate([("1", "3"), ("1", "2"), ("2", "3")], "1", "3")
        self.assertEqual([("1", "3")], performed)

        _, performed = self._migrate([("1", "2"), ("2", "3"), ("1", "3")], "1", "3")
        self.assertEqual([("1", "2"), ("2", "3")], performed)

    def test_unhashable_versions(self):
        """
        Tests that versions which are not hashable can be migrated
        """
        result, _ = self._migrate([([1, 1], [1, 2]), ([1, 0], [1, 1])], [1, 0], [1, 2])
        self.assertTrue(result.success)

    def test_child_and_base_class_migrations_combined(self):
        """
        Tests that a migration path can use both child class and base class migrations
        """
        class Base(VersionedObject):
            version = "3"
            val = 0

        class Child(Base):
            pass

        @migration(Base, "1", "2")
        def migrate_1_to_2(attrs):
            attrs["val"] += 1
            return attrs

        @migration(Child, "2", "3")
        def migrate_2_to_3(attrs):
            attrs["val"] *= 10
            return attrs

        cfg = Child()
        self.assertTrue(Serializer(cfg).from_dict({"version": "1", "val": 1}).success)
        self.assertEqual(20, cfg.val)


class TestMigrationError(TestCase):
    def _check_error(self, exc, old_version, target_version, version_reached):
        self.assertIsInstance(exc, LoadObjectError)
        self.assertIsInstance(exc.result, MigrationResult)
        self.assertFalse(exc.result.success)
        self.assertEqual(old_version, exc.result.old_version)
        self.assertEqual(target_version, exc.result.target_version)
        self.assertEqual(version_reached, exc.result.version_reached)

    def test_all_load_methods(self):
        """
        Tests that all ways of loading an object raise MigrationError if there is no migration
        path, with or without validation, and that the object and the file are not changed
        """
        class TestConfig(VersionedObject):
            version = "3"
            val = 0

        @migration(TestConfig, "1", "2")
        def migrate_1_to_2(attrs):
            return attrs

        tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(tempdir.cleanup)
        filename = os.path.join(tempdir.name, "test_file.json")

        # Older version, newer version, and no version
        for data, reached in [({"version": "1", "val": 5}, "2"), ({"version": "4", "val": 5}, "4"),
                              ({"val": 5}, None)]:
            jsonstr = json.dumps(data)
            with open(filename, 'w') as fh:
                fh.write(jsonstr)

            cfg = TestConfig(initial_values={"val": 7})
            ser = Serializer(cfg)

            def use_file_loader(validate):
                with FileLoader(cfg, filename):
                    self.fail("body should not be executed")

            for validate in (True, False):
                for load in (lambda **kw: ser.from_dict(data, **kw), lambda **kw: ser.from_json(jsonstr, **kw),
                             lambda **kw: ser.from_file(filename, **kw), use_file_loader):
                    with self.assertRaises(MigrationError) as cm:
                        load(validate=validate)

                    self._check_error(cm.exception, data.get("version"), "3", reached)
                    self.assertEqual({"version": "3", "val": 7}, ser.to_dict())

            with open(filename, 'r') as fh:
                self.assertEqual(jsonstr, fh.read())

    def test_error_message(self):
        """
        Tests that the error message contains the class name and versions, including list items
        """
        class Item(VersionedObject):
            version = "2"
            val = 0

        class TestConfig(VersionedObject):
            items = ListField(Item)

        with self.assertRaises(MigrationError) as cm:
            Serializer(Item()).from_dict({"version": "1", "val": 1})

        message = "Unable to migrate Item from version 1 to 2 (reached 1)"
        self.assertEqual(message, str(cm.exception))

        data = {"items": [{"version": "2", "val": 1}, {"version": "1", "val": 1}]}
        with self.assertRaises(MigrationError) as cm:
            Serializer(TestConfig()).from_dict(data)

        self.assertEqual("Invalid Item item at list index 1: " + message, str(cm.exception))
        self._check_error(cm.exception, "1", "2", "1")

        # Exceptions should support pickling, e.g. for use with multiprocessing
        copied = pickle.loads(pickle.dumps(cm.exception))
        self.assertEqual(str(cm.exception), str(copied))
        self._check_error(copied, "1", "2", "1")


class TestMigrationDecorator(TestCase):
    def test_decorator_returns_function(self):
        """
        Tests that a decorated function can still be called, and can be decorated more than once
        """
        class TestConfig(VersionedObject):
            version = "3"
            val = 0

        @migration(TestConfig, "1", "3")
        @migration(TestConfig, "2", "3")
        def migrate(attrs):
            attrs["val"] += 1
            return attrs

        self.assertEqual({"val": 6}, migrate({"val": 5}))

        for version in ("1", "2"):
            cfg = TestConfig()
            Serializer(cfg).from_dict({"version": version, "val": 5})
            self.assertEqual(6, cfg.val)
