class LeadSaveError(RuntimeError):
    """The application's storage could not confirm that a lead was saved."""


class UserRegistrationError(RuntimeError):
    """The application's storage could not confirm the user's registration."""
