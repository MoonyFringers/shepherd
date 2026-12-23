# Copyright (c) 2025 Moony Fringers
# SPDX-License-Identifier: AGPL-3.0-only
#
# This file is part of Shepherd Core Stack.
# Open-source: see LICENSE (AGPL-3.0-only).
# Commercial: see LICENSE-COMMERCIAL or contact licensing@moonyfringers.net.

import os
import pwd
import shutil
import stat
import subprocess
import sys
from pathlib import Path
from typing import Any, Optional

import click

from bundle.manifest import BUNDLE_MANIFEST_FILE
from installer.repository_manager import RepositoryManager
from util import Util, constants

# Command line options
verbose = False
skip_ensure_deps = False
install_method = "binary"
force_source_download = False

# Configuration
exec_dir = Path(__file__).parent.resolve()
py_src_dir = (exec_dir.parent).resolve()
default_install_paths = Util.get_default_install_paths()

# Environment variables with defaults
install_shepctl_dir = Path(
    os.environ.get(
        "INSTALL_SHEPCTL_DIR", str(default_install_paths.install_dir)
    )
).resolve()
symlink_dir = Path(
    os.environ.get("SYMLINK_DIR", str(default_install_paths.symlink_dir))
).resolve()


####################################################
# Parse command line options and define the context
@click.group()
@click.option(
    "-m",
    "--install-method",
    type=click.Choice(["binary", "source"]),
    default="binary",
    help="Specify the installation method (binary or source).",
)
@click.option("-v", "--verbose", is_flag=True, help="Enable verbose mode.")
@click.option(
    "-s",
    "--skip-deps",
    is_flag=True,
    help="Skip ensuring dependencies.",
)
@click.option(
    "-f",
    "--force-source-download",
    is_flag=True,
    help="Force source download during source installation.",
)
@click.pass_context
def cli(
    ctx: click.Context,
    install_method: str,
    verbose: bool,
    skip_deps: bool,
    force_source_download: bool,
) -> None:
    """Shepherd Control Tool Installer"""
    if ctx.obj is None:
        ctx.obj = {}

    # Store options in context for subcommands
    ctx.obj["install_method"] = install_method
    ctx.obj["verbose"] = verbose
    ctx.obj["skip_deps"] = skip_deps
    ctx.obj["force_source_download"] = force_source_download


@cli.command()
@click.option(
    "--bundle-manifest",
    type=click.Path(exists=True, dir_okay=False, path_type=Path),
    default=None,
    help=(
        "bundle.yaml to record in the install dir "
        "(enables `shepctl self update`)."
    ),
)
@click.pass_context
def install(ctx: click.Context, bundle_manifest: Optional[Path]) -> None:
    """Install shepctl."""
    os_info = Util.get_os_info()
    if os_info.system != "darwin" and not Util.is_root():
        Util.print_error_and_die("This script must be run as root")

    global verbose, skip_ensure_deps, install_method
    verbose = ctx.obj["verbose"]
    skip_ensure_deps = ctx.obj["skip_deps"]
    install_method = ctx.obj["install_method"]

    install_shepctl()  # Use the patchable alias
    if bundle_manifest is not None:
        install_bundle_manifest(bundle_manifest, install_shepctl_dir)


@cli.command()
@click.pass_context
def uninstall(ctx: click.Context) -> None:
    """Uninstall shepctl."""
    os_info = Util.get_os_info()
    if os_info.system != "darwin" and not Util.is_root():
        Util.print_error_and_die("This script must be run as root")

    # Get options from context
    global verbose, skip_ensure_deps, install_method
    verbose = ctx.obj["verbose"]
    skip_ensure_deps = ctx.obj["skip_deps"]
    install_method = ctx.obj["install_method"]

    uninstall_shepctl()  # Use the patchable alias


def install_binary() -> None:
    """Install shepctl from binary release."""
    defaults = Util.get_default_install_paths()
    install_shepctl_dir: str = os.environ.get(
        "INSTALL_SHEPCTL_DIR", str(defaults.install_dir)
    )

    version = os.environ.get("VER", "latest")
    url = constants.SHEPCTL_BINARY_URL.format(version=version)

    Util.console.print(
        f"[bold blue]Downloading shepctl binary from {url}...[/bold blue]"
    )
    Util.download_package(
        url,
        f"{install_shepctl_dir}/shepctl-{version}.tar.gz",
    )

    Util.console.print("[bold blue]Extracting...[/bold blue]")
    Util.extract_package(
        f"{install_shepctl_dir}/shepctl-{version}.tar.gz",
        str(install_shepctl_dir),
    )

    Util.console.print("[bold blue]Setting permissions...[/bold blue]")
    os.chmod(f"{install_shepctl_dir}/shepctl", 0o755)
    os.utime(f"{install_shepctl_dir}/shepctl", None)

    symlink_dir = Path(
        os.environ.get("SYMLINK_DIR", str(defaults.symlink_dir))
    ).resolve()
    symlink_path = symlink_dir / "shepctl"
    if not symlink_path.exists():
        Util.console.print(
            f"[bold blue]Creating symlink in {symlink_dir}...[/bold blue]"
        )
        os.symlink(f"{install_shepctl_dir}/shepctl", symlink_path)


def install_bundle_manifest(manifest: Path, install_dir: Path) -> None:
    """Record the bundle descriptor next to `shepctl.py` so the installed
    tool knows its bundle name, version and update channel."""
    dest = install_dir / BUNDLE_MANIFEST_FILE
    shutil.copyfile(manifest, dest)
    dest.chmod(0o644)
    Util.console.print(f"Bundle manifest recorded in {dest}.", style="blue")


def manage_dependencies() -> None:
    """
    Ensure system-level prerequisites required by the selected install method.

    Source installs request additional Python runtime/dev packages.
    """
    Util.console.print("Ensuring dependencies...", style="blue")

    os_info: Any = Util.get_os_info()  # Use the patchable alias

    # Manage dependencies based on OS
    RepositoryManager.install_packages(
        os_info.system,
        os_info.distro,
        os_info.codename,
        install_method == "source",
    )


def manage_python_dependencies() -> None:
    Util.console.print("Installing Python dependencies...", style="blue")

    # Save current directory
    original_dir = os.getcwd()
    os.chdir(install_shepctl_dir)

    try:
        python_path = sys.executable
        Util.run_command(
            [
                python_path,
                "-m",
                "pip",
                "install",
                "-e",
                f"{install_shepctl_dir}",
            ],
            check=True,
        )
    finally:
        # Restore original directory
        os.chdir(original_dir)


# Symbolic links management for source files
# (set to /usr/local/bin by default)
def manage_source_symlinks() -> None:
    bin_path: Path = Path(install_shepctl_dir) / "bin" / "shepctl"
    defaults = Util.get_default_install_paths()
    symlink_dir: Path = Path(
        os.environ.get("SYMLINK_DIR", str(defaults.symlink_dir))
    ).resolve()
    symlink_path = symlink_dir / "shepctl"

    if symlink_path.exists():
        symlink_path.unlink()

    Util.console.print(f"Creating symlink in {symlink_dir}...", style="blue")
    os.symlink(str(bin_path), symlink_path)


def copy_python_sources(src_dir: Path, dest_dir: Path) -> None:
    """Recursively copy all .py files from src_dir to dest_dir, preserving
    directory structure."""
    Util.console.print(
        f"Copying Python source files from {src_dir} to {dest_dir}...",
        style="blue",
    )
    for py_file in src_dir.rglob("*.py"):
        relative_path = py_file.relative_to(src_dir)
        target_path = dest_dir / relative_path
        target_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(py_file, target_path)


def install_requirements_in_venv(py_src_dir: Path, venv_path: Path) -> None:
    """
    Install dependencies from requirements.txt into the given virtualenv.
    - Upgrades pip in the virtual environment.
    - Installs all dependencies listed in requirements.txt.
    - Exits with error if requirements.txt is missing or installation fails.
    """
    pip_path = venv_path / "bin" / "pip"
    req_file = py_src_dir / "requirements.txt"
    Util.console.print(
        "Installing dependencies into virtual environment...", style="blue"
    )
    if req_file.exists():
        try:
            Util.run_command(
                [str(pip_path), "install", "--upgrade", "pip"], check=True
            )
            Util.run_command(
                [str(pip_path), "install", "-r", str(req_file)], check=True
            )
        except Exception as e:
            Util.console.print(
                f"Failed to install dependencies: {e}[", style="red"
            )
            sys.exit(1)
    else:
        Util.console.print(
            f"requirements.txt not found in {py_src_dir}", style="red"
        )
        sys.exit(1)


# Shepherd source files installer (for development purposes)
def install_source() -> None:
    """
    Install shepctl from source into an isolated virtualenv deployment.

    Flow:
    - copy Python sources into the install directory
    - normalize source file permissions
    - create `.venv` and install requirements
    - create a launcher script in `SYMLINK_DIR`
    """
    defaults = Util.get_default_install_paths()
    install_shepctl_dir: Path = Path(
        os.environ.get("INSTALL_SHEPCTL_DIR", str(defaults.install_dir))
    ).resolve()

    # Ensure the installation directory exists
    if not install_shepctl_dir.exists():
        Util.console.print(
            f"Creating installation directory: {install_shepctl_dir}",
            style="blue",
        )
        os.makedirs(install_shepctl_dir, exist_ok=True)

    copy_python_sources(py_src_dir, install_shepctl_dir)
    shutil.copy2(py_src_dir / "version", install_shepctl_dir)
    os.utime(install_shepctl_dir / "version", None)
    set_py_permissions(install_shepctl_dir)
    venv_path = create_virtualenv(install_shepctl_dir)
    install_requirements_in_venv(py_src_dir, venv_path)
    compile_installed_sources(install_shepctl_dir, venv_path)
    create_wrapper_script(install_shepctl_dir, symlink_dir)

    Util.console.print(
        "shepctl installed from source with isolated dependencies.",
        style="green",
    )
    Util.console.print("You can now run it with: shepctl", style="green")


def compile_installed_sources(dest_dir: Path, venv_path: Path) -> None:
    """Compile core with the installed interpreter, excluding its venv."""
    script = """
import compileall
import os
import sys

ok = True
for root, dirs, files in os.walk(sys.argv[1]):
    dirs[:] = [d for d in dirs if d not in ('.venv', '__pycache__')]
    cache = os.path.join(root, '__pycache__')
    if os.path.isdir(cache):
        for name in os.listdir(cache):
            if name.endswith('.pyc'):
                os.unlink(os.path.join(cache, name))
    for name in files:
        if name.endswith('.py'):
            ok = compileall.compile_file(
                os.path.join(root, name), force=True, quiet=1
            ) and ok
    cache = os.path.join(root, '__pycache__')
    if os.path.isdir(cache):
        os.chmod(cache, 0o755)
        for name in os.listdir(cache):
            if name.endswith('.pyc'):
                os.chmod(os.path.join(cache, name), 0o644)
sys.exit(0 if ok else 1)
"""
    env = os.environ.copy()
    env.pop("PYTHONDONTWRITEBYTECODE", None)
    try:
        subprocess.run(
            [
                str(venv_path / "bin" / "python"),
                "-I",
                "-c",
                script,
                str(dest_dir),
            ],
            env=env,
            check=True,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        # The error's own text would repeat the whole script above.
        reason = (
            f"exit code {exc.returncode}"
            if isinstance(exc, subprocess.CalledProcessError)
            else exc
        )
        Util.console.print(
            f"Warning: bytecode compilation failed: {reason}", style="yellow"
        )


def set_py_permissions(dest_dir: Path) -> None:
    """Set permissions 644 for all .py files in dest_dir recursively."""
    for py_file in dest_dir.rglob("*.py"):
        py_file.chmod(0o644)


def set_readable_permissions(dest_dir: Path) -> None:
    """Make an installation tree traversable and readable by all users.

    This mirrors ``chmod -R a+rX`` without following symlinks, and is needed
    when source installation runs as root under a restrictive umask.
    """
    for path in (dest_dir, *dest_dir.rglob("*")):
        if path.is_symlink():
            continue
        mode = stat.S_IMODE(path.stat().st_mode)
        mode |= stat.S_IRUSR | stat.S_IRGRP | stat.S_IROTH
        if path.is_dir() or mode & (stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH):
            mode |= stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH
        path.chmod(mode)


def handle_permission_denied(action: str, path: Path) -> None:
    if Util.get_os_info().system == "darwin":
        Util.print_error_and_die(
            f"Failed to {action} '{path}' due to insufficient permissions.\n"
            "This usually means a previous macOS install was created "
            "with sudo. Re-run `./scripts/install.sh uninstall` to clean "
            "up the legacy install, then run install again without sudo."
        )
    else:
        Util.print_error_and_die(
            f"Failed to {action} '{path}' due to insufficient permissions."
        )


def install_shepctl() -> None:
    """
    Entry point for installer execution after CLI/root checks.

    Existing installation directory is removed before install to guarantee a
    clean state for both binary and source methods.
    """
    Util.console.print("Installing shepctl...", style="blue")

    if not skip_ensure_deps:
        manage_dependencies()

    # Clean existing installation if it exists
    if Path(install_shepctl_dir).exists():
        try:
            shutil.rmtree(Path(install_shepctl_dir))
        except PermissionError:
            handle_permission_denied(
                "remove install directory", install_shepctl_dir
            )
    os.makedirs(Path(install_shepctl_dir), exist_ok=True)

    if install_method == "binary":
        install_binary()
    elif install_method == "source":
        install_source()
    else:
        Util.console.print(
            f"Error: Unknown install method '{install_method}'", style="red"
        )
        sys.exit(1)
    set_readable_permissions(Path(install_shepctl_dir))
    install_completion()


def get_script_completion_src() -> tuple[Path, str]:
    """
    Get the path to the shell completion script for shepctl.
    This is used to install the script in /etc/bash_completion.d.
    """
    scripts_dir = py_src_dir.parent.resolve() / "scripts"
    script_completion_name = "shepctl_completion.sh"
    return scripts_dir / script_completion_name, script_completion_name


def get_completion_dir(system: Optional[str] = None) -> Path:
    current_system = system or Util.get_os_info().system
    if current_system == "darwin":
        defaults = Util.get_default_install_paths(current_system)
        return defaults.symlink_dir.parent / "etc" / "bash_completion.d"
    return Path("/etc/bash_completion.d")


def install_completion() -> None:
    """
    Install shell completion if system bash-completion directory is available.

    Failure to install completion is non-fatal for core CLI functionality.
    """
    completion_dir = get_completion_dir()

    src, script_completion_filename = get_script_completion_src()
    dest = completion_dir / script_completion_filename

    if completion_dir.is_dir():
        Util.console.print(
            "Installing shell completion script...", style="blue"
        )
        try:
            shutil.copy2(src, dest)
            os.chmod(dest, 0o755)
            Util.console.print(
                "Shell completion script installed.", style="green"
            )
        except Exception as e:
            Util.console.print(
                f"Failed to install completion script: {e}", style="red"
            )
    else:
        Util.console.print(
            "Bash completion directory not found. Please install manually.",
            style="yellow",
        )


def uninstall_shepctl() -> None:
    """
    Remove shepctl installation artifacts (install dir, symlink, completion).
    """
    Util.console.print("Uninstalling shepctl...", style="blue")

    # Remove installation directory
    if Path(install_shepctl_dir).exists():
        try:
            shutil.rmtree(install_shepctl_dir)
        except PermissionError:
            handle_permission_denied(
                "remove install directory", install_shepctl_dir
            )
        Util.print(f"Removed {install_shepctl_dir}")

    # Remove symlink
    symlink_path: Path = Path(symlink_dir) / "shepctl"
    if symlink_path.exists():
        try:
            symlink_path.unlink()
        except PermissionError:
            handle_permission_denied("remove symlink", symlink_path)
        Util.print(f"Removed symlink {symlink_path}")

    # Remove autocompletion script
    completion_dir = get_completion_dir()
    completion_script = completion_dir / "shepctl_completion.sh"
    if completion_script.exists():
        try:
            completion_script.unlink()
        except PermissionError:
            handle_permission_denied(
                "remove completion script", completion_script
            )
        Util.print(f"Removed completion script {completion_script}")

    Util.print("Uninstalled")


def create_wrapper_script(
    install_dir: Path, symlink_dir: Path, script_name: str = "shepctl"
) -> None:
    """
    Create a launcher script that pins execution to the install-local
    virtualenv.
    """
    # Ensure the symlink directory exists
    symlink_dir.mkdir(parents=True, exist_ok=True)
    wrapper_path = symlink_dir / script_name
    venv_python = install_dir / ".venv" / "bin" / "python"
    shepctl_py = install_dir / "shepctl.py"
    # Write the wrapper script
    wrapper_content = (
        "#!/bin/sh\n" f'exec "{venv_python}" "{shepctl_py}" "$@"\n'
    )
    with open(wrapper_path, "w") as f:
        f.write(wrapper_content)
    # Make the script executable
    wrapper_path.chmod(0o755)


def create_virtualenv(install_dir: Path) -> Path:
    """
    Create a Python virtual environment in install_dir/.venv and set ownership
    of the entire .venv directory to the invoking (non-root) user.

    Installer typically runs as root; ownership handoff prevents later
    permission issues for day-to-day package/script updates.
    Returns the Path to the created virtualenv.
    """
    Util.console.print("Creating Python virtual environment...", style="blue")
    python_path = sys.executable
    venv_path = install_dir / ".venv"
    if not venv_path.exists():
        Util.run_command(
            [python_path, "-m", "venv", str(venv_path)],
            check=True,
        )
    if hasattr(os, "chown"):
        # On Unix, hand ownership back to the invoking user so future updates
        # do not require root.
        user = Util.get_current_user()
        uid = pwd.getpwnam(user).pw_uid
        gid = pwd.getpwnam(user).pw_gid
        for root, dirs, files in os.walk(venv_path):
            os.chown(root, uid, gid)
            for d in dirs:
                os.chown(os.path.join(root, d), uid, gid)
            for f in files:
                os.chown(os.path.join(root, f), uid, gid)
    return venv_path


if __name__ == "__main__":
    cli()
