FROM public.ecr.aws/lambda/python:3.13

ARG TACTUS_REQUIREMENT="tactus[aws]>=0.55.0"
ARG OPERATOR_POLICY_BASE64=""

RUN if echo "${TACTUS_REQUIREMENT}" | grep -q "git+"; then dnf install -y git && dnf clean all; fi
RUN pip install --no-cache-dir "${TACTUS_REQUIREMENT}"

COPY 08-reactive-agents/01-short-run-support-agent.tac ${LAMBDA_TASK_ROOT}/short_run_support_agent.tac

RUN if [ -n "${OPERATOR_POLICY_BASE64}" ]; then echo "${OPERATOR_POLICY_BASE64}" | base64 -d > ${LAMBDA_TASK_ROOT}/operator_policy.dw; fi

ENV TACTUS_PROCEDURE_PATH=short_run_support_agent.tac

CMD ["tactus.session.lambda_handler.handler"]
