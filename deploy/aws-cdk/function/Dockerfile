FROM public.ecr.aws/lambda/python:3.13

ARG TACTUS_REQUIREMENT="tactus[aws-durable]"

RUN if echo "${TACTUS_REQUIREMENT}" | grep -q "git+"; then dnf install -y git && dnf clean all; fi
RUN pip install --no-cache-dir "${TACTUS_REQUIREMENT}"

COPY procedure.tac ${LAMBDA_TASK_ROOT}/procedure.tac

ENV TACTUS_PROCEDURE_PATH=procedure.tac

CMD ["tactus.adapters.aws_durable.lambda_handler.handler"]
