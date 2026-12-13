cd /d %~dp0

IF EXIST venv (
	ECHO Starting the Virtual Environment
	start cmd /k %~dp0\venv\Scripts\activate.bat
) ELSE (
	ECHO Creating the Virtual Environment
	start cmd /k "python3.14-64.exe" -m venv %~dp0\venv
)
