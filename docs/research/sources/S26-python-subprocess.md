# Extract: S26-python-subprocess

Quoted verbatim from the stored markdown of this source.

> start_new_session=False, pass_fds=(), *, group=None, extra_groups=None, user=None, umask=-1, encoding=None, errors=None, text=None, pipesize=-1, process_group=None)¶ Execute a child program in a new process. On POSIX, the class uses os.execvpe()-like behavior to execute the child program. On Windows, the class uses the Windows CreateProcess() function. The arguments to Popen are as follows.

- locator: markdown, whitespace-normalised text starting at character 12696 (line 1)

> creationflags parameter to specify that a new process group will be created. This flag is necessary for using os.kill() on the subprocess. This flag is ignored if CREATE_NEW_CONSOLE is specified. subprocess.ABOVE_NORMAL_PRIORITY_CLASS¶ A Popen creationflags parameter to specify that a new process will have an above average priority. Added in version 3.7.

- locator: markdown, whitespace-normalised text starting at character 38707 (line 1)
