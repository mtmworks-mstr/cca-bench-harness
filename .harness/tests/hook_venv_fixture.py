"""Prepare an isolated interpreter without synchronizing dependencies."""
import subprocess
import sys
import sysconfig


def prepare_venv(root):
    subprocess.run([sys.executable, '-m', 'venv', '--without-pip', str(root / '.venv')], check=True)


prepare_venv.purelib = sysconfig.get_paths()['purelib']
