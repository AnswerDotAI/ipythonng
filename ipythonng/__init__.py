"IPython extension for terminal markdown, Kitty images, richer output history, and PTY job control."

__version__ = "0.0.5"

from .extension import load_ipython_extension, unload_ipython_extension

__all__ = ["__version__", "load_ipython_extension", "unload_ipython_extension"]
