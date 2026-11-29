# -*- coding: utf-8 -*-
"""schoolweb 桌面客户端 MSI 打包（cx_Freeze bdist_msi）。

用法：python setup_msi.py bdist_msi   → dist/*.msi（下载安装版）
"""
import os
import sys

from cx_Freeze import Executable, setup

ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(ROOT, "client"))

setup(
    name="schoolweb-client",
    version="1.0.0",
    description="schoolweb 大屏连接客户端 v1.0",
    options={
        "build_exe": {
            "packages": [],
            "include_files": [os.path.join(ROOT, "schoolweb.ico")],
            "excludes": ["tkinter.test", "test", "unittest"],
        },
    },
    executables=[
        Executable(
            os.path.join(ROOT, "app.py"),
            base="gui",
            icon=os.path.join(ROOT, "schoolweb.ico"),
            shortcut_name="schoolweb 客户端",
            shortcut_dir="ProgramMenuFolder",
        ),
    ],
)
