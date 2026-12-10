FROM public.ecr.aws/lambda/python:3.13

ARG TACTUS_REQUIREMENT="tactus[aws]"

RUN if echo "${TACTUS_REQUIREMENT}" | grep -q "git+"; then dnf install -y git && dnf clean all; fi
RUN pip install --no-cache-dir "${TACTUS_REQUIREMENT}"

COPY 08-reactive-agents/01-short-run-support-agent.tac ${LAMBDA_TASK_ROOT}/short_run_support_agent.tac

ENV TACTUS_PROCEDURE_PATH=short_run_support_agent.tac

CMD ["tactus.session.lambda_handler.handler"]
