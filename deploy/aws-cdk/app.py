import aws_cdk as cdk

from durable_demo.stack import DurableLongRunningStack
from event_driven_demo.stack import EventDrivenDeskStack
from shared_options import selected_stack_names, validated_stack_name_prefix
from short_run_demo.stack import ShortRunDeskStack

app = cdk.App()

stack_name_suffix = app.node.try_get_context("stack_name_suffix") or ""
bootstrap_qualifier = app.node.try_get_context("bootstrap_qualifier")
selected_names = selected_stack_names(app)
stack_options = {}
if bootstrap_qualifier:
    stack_options["synthesizer"] = cdk.DefaultStackSynthesizer(qualifier=bootstrap_qualifier)

stack_classes_by_base_name = {
    "TactusDurableLongRunning": DurableLongRunningStack,
    "TactusEventDrivenDesk": EventDrivenDeskStack,
    "TactusShortRunDesk": ShortRunDeskStack,
}
stack_name_prefix = validated_stack_name_prefix(
    app, max(len(base_name) for base_name in stack_classes_by_base_name), stack_name_suffix
)
for base_name, stack_class in stack_classes_by_base_name.items():
    if selected_names is None or base_name in selected_names:
        stack_class(app, f"{stack_name_prefix}{base_name}{stack_name_suffix}", **stack_options)
app.synth()
