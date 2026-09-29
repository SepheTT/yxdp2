"""Run the new short-date regression against frozen rule21 code, in memory."""
import subprocess,sys,unittest
from offline import ROOT
from app.services import patient_record_fact_horizontal as h
source=subprocess.check_output(['git','show','6096f03bf8ff93b95a42fd1b4b9ae17217490b08:backend/app/services/patient_record_fact_horizontal.py'],cwd=ROOT,text=True)
exec(compile(source,'rule21-horizontal','exec'),h.__dict__)
from tests.unit.test_patient_record_facts_fix13 import Fix13Tests
result=unittest.TextTestRunner(verbosity=2).run(unittest.TestSuite([Fix13Tests('test_real_short_dates_keep_five_literal_vitals')]))
sys.exit(not result.wasSuccessful())
