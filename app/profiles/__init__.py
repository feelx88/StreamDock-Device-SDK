import importlib
import inspect
import pkgutil


def _discover_profile_classes():
    classes = {}
    for module_info in pkgutil.iter_modules(__path__):
        module = importlib.import_module(f"{__name__}.{module_info.name}")
        for _, obj in inspect.getmembers(module, inspect.isclass):
            if obj.__module__ == module.__name__ and hasattr(obj, "get_mappings"):
                classes[obj.__name__] = obj
    return classes


def resolve_profile_class(name):
    """Return the profile class matching a config class name."""
    classes = _discover_profile_classes()
    profile_class = classes.get(name)
    if profile_class is None:
        available = sorted(classes)
        raise ValueError(f"Unknown profile {name!r}. Available profiles: {available}")
    return profile_class


def profile_class_for_usb_id(usb_id, profiles_config):
    """Resolve a profile class for a USB device id.

    ``usb_id`` is the normalized ``"vvvv:pppp"`` vendor/product id string.
    ``profiles_config`` maps USB IDs to profile class names.
    """
    profile_name = profiles_config.get(usb_id) or profiles_config.get("default")
    return resolve_profile_class(profile_name)
