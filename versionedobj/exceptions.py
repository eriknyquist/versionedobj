
class InvalidFilterError(Exception):
    """
    Exception raised whenever 'only' and 'ignore' filters are used at the same time
    """
    pass


class LoadObjectError(Exception):
    """
    Exception raised whenever saved object data cannot be loaded, because of a JSON parser error
    or a failed object migration
    """
    pass


class MigrationError(LoadObjectError):
    """
    Exception raised whenever saved object data cannot be loaded, because there are no migrations
    to get from the saved version to the current version

    :ivar versionedobj.object.MigrationResult result: describes the migration that was attempted
    """
    def __init__(self, message, result=None):
        super().__init__(message)
        self.result = result


class InputValidationError(Exception):
    """
    Exception raised whenever validation of a serialized object fails
    """
    pass


class InvalidVersionAttributeError(Exception):
    """
    Exception raised whenever a nested VersionedObject has a 'version' attribute
    """
    pass
