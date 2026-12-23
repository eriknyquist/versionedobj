import os
from unittest import TestCase

from versionedobj import types, VersionedObject


class Val(VersionedObject):
    val = 0

    def __init__(self, val=0):
        super(Val, self).__init__(initial_values={"val": val})

class WrongVal(VersionedObject):
    val = 0

    def __init__(self, val=0):
        super(WrongVal, self).__init__(initial_values={"val": val})


class TestTypes(TestCase):
    def test_exceptions(self):
        """
        Tests that types.ListField throws all the expected exceptions
        """
        # init errors
        self.assertRaises(ValueError, types.ListField, 5)
        self.assertRaises(ValueError, types.ListField, "hdth")
        self.assertRaises(ValueError, types.ListField, True)
        self.assertRaises(ValueError, types.ListField, 44.4)
        self.assertRaises(ValueError, types.ListField, [44.4])
        self.assertRaises(ValueError, types.ListField, [Val(1), 44.4])
        self.assertRaises(ValueError, types.ListField, [])
        self.assertRaises(ValueError, types.ListField, [Val(1), WrongVal(1)])

        # append errors
        x = types.ListField([Val(1), Val(2)])
        self.assertRaises(ValueError, x.append, WrongVal(1))

        # insert errors
        self.assertRaises(ValueError, x.insert, 0, WrongVal(1))
        self.assertRaises(IndexError, x.insert, 99, Val(1))

        # index read error
        read_exception = False
        try:
            _ = x[99]
        except IndexError:
            read_exception = True
        self.assertTrue(read_exception)

        # index write error
        write_exception = False
        try:
            x[99] = Val(1)
        except IndexError:
            write_exception = True
        self.assertTrue(write_exception)

        # delete index error
        del_exception = False
        try:
            del x[99]
        except IndexError:
            del_exception = True
        self.assertTrue(del_exception)

    def test_list_basic(self):
        """
        Tests that types.ListField behaves like a list for basic/common operations
        """
        source_data = [Val(1), Val(2), Val(3), Val(4)]
        x = types.ListField(source_data)

        # List equality
        self.assertEqual(x, source_data)
        self.assertEqual(x, types.ListField(source_data))

        # List length
        self.assertEqual(len(x), len(source_data))

        # Reading by index
        self.assertEqual(x[2], source_data[2])

        # Setting by index
        x[2] = Val(333)
        self.assertEqual(x[2], Val(333))
        self.assertEqual(x, [Val(1), Val(2), Val(333), Val(4)])

        # Appending
        x.append(Val(5))
        self.assertEqual(x, [Val(1), Val(2), Val(333), Val(4), Val(5)])
        self.assertEqual(len(x), len(source_data) + 1)
        x.append(Val(66))
        self.assertEqual(x, [Val(1), Val(2), Val(333), Val(4), Val(5), Val(66)])
        self.assertEqual(len(x), len(source_data) + 2)

        # Inserting
        x.insert(0, Val(None))
        self.assertEqual(x, [Val(None), Val(1), Val(2), Val(333), Val(4), Val(5), Val(66)])
        self.assertEqual(len(x), len(source_data) + 3)
        x.insert(3, Val("!"))
        self.assertEqual(x, [Val(None), Val(1), Val(2), Val("!"), Val(333), Val(4), Val(5), Val(66)])
        self.assertEqual(len(x), len(source_data) + 4)

    def test_list_iteration(self):
        """
        Tests that types.ListField behaves like a list for iteration stuff
        """
        source_data = [Val(1), Val(2), Val(3), Val(4), Val(True), Val(33.3), Val(1212123)]
        x = types.ListField(source_data)

        # Iteration
        count = 0
        for value in x:
            self.assertEqual(x[count], source_data[count])
            count += 1

        for i in range(len(x)):
            self.assertEqual(x[i], source_data[i])

    def test_list_combining(self):
        """
        Tests that types.ListField behaves like a list when adding lists together
        """
        x = types.ListField([Val(5), Val(6), Val(7)])

        # test __iadd__
        x += [Val(8), Val(9)]
        self.assertEqual(x, [Val(5), Val(6), Val(7), Val(8), Val(9)])
        x += types.ListField([Val(10), Val(11)])
        self.assertEqual(x, [Val(5), Val(6), Val(7), Val(8), Val(9), Val(10), Val(11)])

        # test __add__
        x1 = x + [Val(12), Val(13)]
        self.assertEqual(x1, [Val(5), Val(6), Val(7), Val(8), Val(9), Val(10), Val(11), Val(12), Val(13)])

        x2 = x1 + types.ListField([Val(14), Val(15)])
        self.assertEqual(x2, [Val(5), Val(6), Val(7), Val(8), Val(9), Val(10), Val(11), Val(12), Val(13),
                              Val(14), Val(15)])

    def test_list_to_from_dict(self):
        """
        Tests that types.ListField behaves as expected when serialized to and from a dict
        """

        test_data = [
            ([Val(1), Val(2), Val(3)], [{'val': 1}, {'val': 2}, {'val': 3}]),
            ([Val("abc"), Val("def"), Val("ghi")], [{'val': "abc"}, {'val': "def"}, {'val': "ghi"}]),
            ([Val(True), Val(False)], [{'val': True}, {'val': False}]),
            ([Val(1), Val("qqq"), Val(38.6)], [{'val': 1}, {'val': "qqq"}, {'val': 38.6}]),
        ]

        for input_list, expected_dict in test_data:
            L = types.ListField(input_list)
            L2 = types.ListField(Val)
            L2.from_dict(expected_dict)

            self.assertEqual(L.to_dict(), expected_dict)
            self.assertEqual(L, L2)


class SubVal(Val):
    pass


class ListConfig(VersionedObject):
    a = 1
    items = types.ListField(Val)


class TestListOperations(TestCase):
    def _list(self, *values):
        return types.ListField([Val(v) for v in values])

    def _vals(self, x):
        self.assertIsInstance(x, types.ListField)
        return [i.val for i in x]

    def test_equality(self):
        """
        Tests comparing ListFields to other types, directly and via the containing object
        """
        x = self._list(1, 2)
        self.assertTrue(x == [Val(1), Val(2)])
        self.assertTrue([Val(1), Val(2)] == x)
        self.assertFalse(x != self._list(1, 2))
        self.assertTrue(x != self._list(2, 1))

        for other in (None, 5, "", "ab", {}, (), object()):
            self.assertFalse(x == other)
            self.assertTrue(x != other)
            self.assertFalse(types.ListField(Val) == other)

        cfg = ListConfig()
        self.assertFalse(5 in cfg)
        self.assertTrue(1 in cfg)
        self.assertTrue([] in cfg)

        cfg.items = None
        self.assertFalse(cfg == ListConfig())
        self.assertFalse(ListConfig() == cfg)

    def test_slices(self):
        """
        Tests reading, writing and deleting slices
        """
        x = self._list(1, 2, 3, 4)
        self.assertEqual([1, 2], self._vals(x[:2]))
        self.assertEqual([4, 3, 2, 1], self._vals(x[::-1]))
        self.assertEqual([], self._vals(x[10:]))

        x[1:3] = (Val(v) for v in (7, 8, 9))
        self.assertEqual([1, 7, 8, 9, 4], self._vals(x))

        with self.assertRaises(ValueError):
            x[1:3] = [Val(1), WrongVal(1)]

        self.assertEqual([1, 7, 8, 9, 4], self._vals(x))

        del x[1:4]
        self.assertEqual([1, 4], self._vals(x))
        self.assertEqual(4, x[-1].val)
        self.assertRaises(IndexError, lambda: x[-3])

    def test_insert(self):
        """
        Tests inserting into an empty list, and at the end of a list
        """
        x = types.ListField(Val)
        x.insert(0, Val(1))
        x.insert(1, Val(3))
        x.insert(-1, Val(2))
        self.assertEqual([1, 2, 3], self._vals(x))
        self.assertRaises(IndexError, x.insert, 4, Val(1))

    def test_construction(self):
        """
        Tests creating a list from a generator, or from another list
        """
        self.assertEqual([0, 1, 2], self._vals(types.ListField(Val(i) for i in range(3))))

        x = types.ListField(types.ListField(Val))
        x.append(Val(1))
        self.assertRaises(ValueError, x.append, WrongVal(1))

        source = [Val(1)]
        types.ListField(source).append(Val(2))
        self.assertEqual(1, len(source))

    def test_adding(self):
        """
        Tests that adding lists keeps the item class, and checks the type of all items
        """
        empty = types.ListField(Val)
        for x in (empty + [], [] + empty, empty + types.ListField(Val)):
            self.assertEqual([], self._vals(x))
            x.append(Val(1))
            self.assertRaises(ValueError, x.append, WrongVal(1))

        self.assertEqual(0, len(empty))
        self.assertEqual([1, 2], self._vals([Val(1)] + self._list(2)))

        x = self._list(1)
        for bad in ([5], "a", [Val(2), WrongVal(1)], [Val(2), SubVal(1)], types.ListField([WrongVal(1)])):
            self.assertRaises(ValueError, x.__add__, bad)
            self.assertRaises(ValueError, x.__radd__, bad)
            self.assertRaises(ValueError, x.__iadd__, bad)
            self.assertRaises(ValueError, x.extend, bad)
            self.assertEqual([1], self._vals(x))

        self.assertRaises(TypeError, x.extend, 5)

        original = x
        x += x
        self.assertIs(original, x)
        self.assertEqual([1, 1], self._vals(x))

    def test_subclass_items(self):
        """
        Tests that instances of a sub-class are always rejected
        """
        x = self._list(1)
        self.assertRaises(ValueError, x.append, SubVal(1))
        self.assertRaises(ValueError, x.insert, 0, SubVal(1))
        self.assertRaises(ValueError, x.__setitem__, 0, SubVal(1))
        self.assertRaises(ValueError, types.ListField, [Val(1), SubVal(1)])

    def test_list_methods(self):
        """
        Tests that the other methods of a regular list are available
        """
        x = self._list(3, 1, 2)
        x.extend([Val(1)])
        self.assertEqual([3, 1, 2, 1], self._vals(x))
        self.assertEqual(1, x.index(Val(1)))
        self.assertEqual(2, x.count(Val(1)))
        self.assertTrue(Val(2) in x)
        self.assertFalse(Val(9) in x)
        self.assertRaises(ValueError, x.index, Val(9))

        x.remove(Val(1))
        self.assertEqual([3, 2, 1], self._vals(x))
        self.assertEqual(1, x.pop().val)
        self.assertEqual(3, x.pop(0).val)

        x = self._list(3, 1, 2)
        y = x.copy()
        x.sort(key=lambda i: i.val)
        self.assertEqual([1, 2, 3], self._vals(x))
        x.sort(key=lambda i: i.val, reverse=True)
        self.assertEqual([3, 2, 1], self._vals(x))
        x.reverse()
        self.assertEqual([1, 2, 3], self._vals(x))
        self.assertEqual([3, 2, 1], [i.val for i in reversed(x)])
        self.assertEqual([3, 1, 2], self._vals(y))

        x.clear()
        self.assertEqual([], self._vals(x))
        self.assertRaises(IndexError, x.pop)

        missing = [n for n in dir(list) if not n.startswith('_') and not hasattr(types.ListField, n)]
        self.assertEqual([], missing)
