--[[
Example: A decision decides whether an agent runs at all

A shared support inbox receives real questions, but also thank-you notes,
out-of-office replies and receipts. Starting an agent for each of them costs
time and tokens. A decision is a cheap first step: one yes or no question,
and the agent only runs when the answer is not a clear "no".

Note which way the doubt goes. An unsure message still gets the agent,
because ignoring a real customer is the worse mistake.

To run this example with a message the gate turns away (uses the mock below, so no key is needed):
tactus run 10-decisions/06-decision-gates-an-agent.tac --param message="I am out of the office until Monday."

To run it with a message that reaches the agent (the decision still uses its mock; the agent needs OPENAI_API_KEY):
tactus run 10-decisions/06-decision-gates-an-agent.tac --param message="My invoice shows the wrong company name."

To run its specifications without a key:
tactus test 10-decisions/06-decision-gates-an-agent.tac --mock
]]--

needs_reply = Decision {
    provider = "typesafe",
    model = "jev-1.14.0",

    questions = {
        expects_answer = question.yes_no {
            "The sender expects an answer from the support team.",
            yes = "They ask a question, report a problem or request something",
            no = "A thank-you, an automatic reply, a receipt or a newsletter",
            yes_above = 0.7,
            no_below = 0.1,
        },
    }
}

responder = Agent {
    provider = "openai",
    model = "gpt-6-luna",
    system_prompt = "You are a support assistant. Write a short, polite reply to the customer's message. Do not promise refunds or dates.",
}

Mocks {
    needs_reply = {
        conditional = {
            { when = { evidence = "contains: out of the office" }, returns = { expects_answer = 0.02 } },
        },
        returns = { expects_answer = 0.95 },
    }
}

Procedure {
    input = {
        message = field.string{required = true, description = "An incoming message from the shared inbox"},
    },
    output = {
        agent_ran = field.boolean{required = true},
        reply = field.string{required = true, description = "The drafted reply, or empty when none is needed"},
        verdict = field.string{required = true, description = "What the gate said: yes, no or unsure"},
    },
    function(input)
        local answers = needs_reply(input.message)
        local verdict = answers.expects_answer.verdict

        -- Only a confident "no" skips the agent.
        if verdict == "no" then
            return { agent_ran = false, reply = "", verdict = verdict }
        end

        local result = responder({ message = input.message })
        local reply = result and (result.output or result) or ""

        return { agent_ran = true, reply = tostring(reply), verdict = verdict }
    end
}

Specification([[
Feature: A decision gates the agent

  Scenario: A real question reaches the agent
    Given the procedure has started
    And the agent "responder" responds with "Thanks for telling us. We will correct the company name on your invoice."
    And the input message is "My invoice shows the wrong company name."
    When the procedure runs
    Then the procedure should complete successfully
    And the decision "needs_reply" should be asked exactly 1 time
    And the output verdict should be "yes"
    And the output agent_ran should be true
    And the output reply should be "Thanks for telling us. We will correct the company name on your invoice."

  Scenario: An automatic reply never starts the agent
    Given the procedure has started
    And the input message is "I am out of the office until Monday and will reply when I return."
    When the procedure runs
    Then the procedure should complete successfully
    And the output verdict should be "no"
    And the output agent_ran should be false
    And the output reply should be ""

  Scenario: When the gate is unsure, the agent still runs
    Given the procedure has started
    And the decision "needs_reply" answers "expects_answer" with 0.4
    And the agent "responder" responds with "Thanks for your note. Is there anything we can help with?"
    And the input message is "Interesting update."
    When the procedure runs
    Then the procedure should complete successfully
    And the output verdict should be "unsure"
    And the output agent_ran should be true
    And the output reply should be "Thanks for your note. Is there anything we can help with?"
]])
