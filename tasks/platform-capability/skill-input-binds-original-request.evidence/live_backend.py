from app.main import app
# Isolated instance: skip global startup repair/migrations/schedulers.
app.state.startup_complete = True
