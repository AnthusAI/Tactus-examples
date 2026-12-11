FROM public.ecr.aws/lambda/python:3.13

ARG TACTUS_REQUIREMENT="tactus[aws-durable]>=0.55.0"
ARG OPERATOR_POLICY_BASE64=""

RUN if echo "${TACTUS_REQUIREMENT}" | grep -q "git+"; then dnf install -y git && dnf clean all; fi
RUN pip install --no-cache-dir "${TACTUS_REQUIREMENT}"

COPY 09-reactive-procedures/01-reactive-refund-desk.tac ${LAMBDA_TASK_ROOT}/reactive_refund_desk.tac
COPY deploy/aws-cdk/event_forwarder/event_mapping.py deploy/aws-cdk/event_forwarder/event_forwarder.py ${LAMBDA_TASK_ROOT}/

RUN if [ -n "${OPERATOR_POLICY_BASE64}" ]; then echo "${OPERATOR_POLICY_BASE64}" | base64 -d > ${LAMBDA_TASK_ROOT}/operator_policy.dw; fi

ENV TACTUS_PROCEDURE_PATH=reactive_refund_desk.tac

CMD ["tactus.adapters.aws_durable.reactive_lambda_handler.handler"]
