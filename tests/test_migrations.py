import itertools
from unittest import TestCase

from versionedobj import VersionedObject, Serializer, migration


class TestMigrationOrder(TestCase):
    def _migrate(self, steps, from_version, to_version):
        """
        Add migrations for the given (from, to) steps, load an object with the given version,
        and return the MigrationResult along with the steps that were performed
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
        result = Serializer(cfg).from_dict({"version": from_version, "val": 5})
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
