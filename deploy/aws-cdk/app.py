import aws_cdk as cdk

from durable_demo.stack import DurableLongRunningStack

app = cdk.App()
DurableLongRunningStack(app, "TactusDurableLongRunning")
app.synth()
