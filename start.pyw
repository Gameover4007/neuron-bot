# Starte app.py ohne Terminal-Fenster (Windows)
# Doppelklick auf diese Datei = App öffnet sich still
import runpy, os
os.chdir(os.path.dirname(os.path.abspath(__file__)))
runpy.run_path("app.py", run_name="__main__")
