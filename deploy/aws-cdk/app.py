import aws_cdk as cdk

from durable_demo.stack import DurableLongRunningStack
from event_driven_demo.stack import EventDrivenDeskStack

app = cdk.App()
DurableLongRunningStack(app, "TactusDurableLongRunning")
EventDrivenDeskStack(app, "TactusEventDrivenDesk")
app.synth()
