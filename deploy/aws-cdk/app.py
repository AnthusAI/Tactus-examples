import aws_cdk as cdk

from durable_demo.stack import DurableLongRunningStack
from event_driven_demo.stack import EventDrivenDeskStack
from short_run_demo.stack import ShortRunDeskStack

app = cdk.App()

stack_name_suffix = app.node.try_get_context("stack_name_suffix") or ""
bootstrap_qualifier = app.node.try_get_context("bootstrap_qualifier")
stack_options = {}
if bootstrap_qualifier:
    stack_options["synthesizer"] = cdk.DefaultStackSynthesizer(qualifier=bootstrap_qualifier)

DurableLongRunningStack(app, f"TactusDurableLongRunning{stack_name_suffix}", **stack_options)
EventDrivenDeskStack(app, f"TactusEventDrivenDesk{stack_name_suffix}", **stack_options)
ShortRunDeskStack(app, f"TactusShortRunDesk{stack_name_suffix}", **stack_options)
app.synth()
