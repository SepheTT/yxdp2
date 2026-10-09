# Existing populated local DB; no bootstrap, repair or global reconciler.
from app.main import app
app.state.startup_complete = True
