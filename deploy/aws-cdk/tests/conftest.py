import sys
from pathlib import Path

DEPLOY_DIRECTORY = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(DEPLOY_DIRECTORY))
sys.path.insert(0, str(DEPLOY_DIRECTORY / "approval_endpoint"))
sys.path.insert(0, str(DEPLOY_DIRECTORY / "event_forwarder"))
sys.path.insert(0, str(DEPLOY_DIRECTORY / "outbound_sender"))
