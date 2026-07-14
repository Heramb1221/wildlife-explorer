import json
import os
from config import STATE_FILE


def load_state():
    if os.path.exists(STATE_FILE):
        with open(STATE_FILE, "r") as f:
            return json.load(f)
    return {}


def save_state(state):
    with open(STATE_FILE, "w") as f:
        json.dump(state, f, indent=2, default=str)


def update_state(**kwargs):
    state = load_state()
    state.update(kwargs)
    save_state(state)
    return state
