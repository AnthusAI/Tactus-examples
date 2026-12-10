import aws_cdk as cdk

from durable_demo.stack import DurableLongRunningStack
from event_driven_demo.stack import EventDrivenDeskStack
from short_run_demo.stack import ShortRunDeskStack

app = cdk.App()
DurableLongRunningStack(app, "TactusDurableLongRunning")
EventDrivenDeskStack(app, "TactusEventDrivenDesk")
ShortRunDeskStack(app, "TactusShortRunDesk")
app.synth()
