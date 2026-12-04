@echo off
rem ai: the local AI writes a command from what you ask, or explains what a command printed (AI Workstation).
"%~dp0..\.venv\Scripts\python.exe" -m aitext.shellhelp %*
