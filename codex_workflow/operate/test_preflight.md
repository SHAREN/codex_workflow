# Test environment preflight

Use the installed `runtime/test_preflight.py` from the directory, interpreter
and shell that will run the suite. Name only prerequisites required by that
suite. A Python browser suite that also invokes Node might use:

    python -B WORKFLOW_RUNTIME/test_preflight.py --tool node --dist aiohttp --dist playwright

A test targeting WSL can add `--expect-platform wsl`; a native Windows suite
can add `--expect-platform windows`. Running in PowerShell on Windows does
not verify WSL. In a virtual environment use its Python, not another installation.
The report names the actual interpreter, working directory and platform.

`--dist` checks installed Python distribution metadata without importing the
package. It does not check Node modules. `--tool` checks external commands in
this process's PATH, not shell aliases. For a known required native binary,
including an explicitly configured browser, add `--executable PATH`; relative
paths are resolved from the test directory. A Playwright package is not proof
that the selected browser and host libraries are present.

The command prints one JSON record, performs no installs or network access,
and runs no tools, browser or test. Exit 0 means the **declared prerequisites
were found**, 1 means something is missing or the OS differs, 2 means invalid
input or a probe error. It does not validate version constraints, successful
imports, browser launches or product behavior. Keep the suite's normal gates.

Pass the short result once within the same task and unchanged environment.
Repeat after changing interpreter, PATH, packages, browser, test root or target
host. Use the existing check-evidence workflow for actual test results. Share
only the needed facts, not private absolute paths or unrelated environment data.
