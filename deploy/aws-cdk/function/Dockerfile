FROM public.ecr.aws/lambda/python:3.13

ARG TACTUS_REQUIREMENT="tactus[aws-durable]"

RUN if echo "${TACTUS_REQUIREMENT}" | grep -q "git+"; then dnf install -y git && dnf clean all; fi
RUN pip install --no-cache-dir "${TACTUS_REQUIREMENT}"

COPY procedure.tac ${LAMBDA_TASK_ROOT}/procedure.tac
COPY pending_approvals.py ${LAMBDA_TASK_ROOT}/pending_approvals.py

ENV TACTUS_PROCEDURE_PATH=procedure.tac
ENV TACTUS_APPROVAL_HANDLER=pending_approvals:record_notice

CMD ["tactus.adapters.aws_durable.lambda_handler.handler"]
