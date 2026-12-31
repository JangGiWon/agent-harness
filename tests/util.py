"""Shared by the tests that make git repositories."""
import os
import shutil

# git's background maintenance would still write into a repository that a test deletes
os.environ.update(GIT_CONFIG_COUNT="1", GIT_CONFIG_KEY_0="maintenance.auto", GIT_CONFIG_VALUE_0="false")


def rmtree(path):
    """shutil.rmtree, also for git's read-only object files on Windows."""
    def writable(func, p, exc_info):
        if os.name != "nt":
            raise exc_info[1]
        os.chmod(p, 0o700)
        func(p)
    shutil.rmtree(path, onerror=writable)
