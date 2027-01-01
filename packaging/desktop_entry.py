"""Точка входа PyInstaller для десктопного Nocturne.

Запуск из собранного onedir/onefile: PyInstaller уже положил пакеты core/ и
desktop/ в бандл, поэтому достаточно импортировать и вызвать main().
"""
import os
import sys

# На всякий случай добавляем каталог рядом с exe (onedir) в sys.path.
if getattr(sys, "frozen", False):
    _exe_dir = os.path.dirname(os.path.abspath(sys.executable))
    if _exe_dir not in sys.path:
        sys.path.insert(0, _exe_dir)

from desktop.app import main  # noqa: E402

if __name__ == "__main__":
    main()
