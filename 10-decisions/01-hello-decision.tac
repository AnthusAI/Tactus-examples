--[[
Example: Hello, decision

A decision model answers closed questions about evidence. It does not write
text. This is the smallest useful one: a single yes or no question about a
customer's message, with two thresholds that turn the model's probability
into a three-way verdict: "yes", "no" or "unsure".

To run this example (uses the mock below, so no key is needed):
tactus run 10-decisions/01-hello-decision.tac --param message="Please cancel my subscription"

To ask the real model instead (needs TYPESAFE_API_KEY):
tactus run 10-decisions/01-hello-decision.tac --real-all --param message="Please cancel my subscription"

To run its specifications without a key:
tactus test 10-decisions/01-hello-decision.tac --mock
]]--

-- The name on the left, `cancellation`, is the decision's name. The mock and
-- the specification below refer to it by that name.
cancellation = Decision {
    provider = "typesafe",
    model = "jev-1.14.0",

    questions = {
        -- The first value is the instruction: a statement the model judges
        -- against the evidence. The answer is the probability that it is true.
        wants_to_cancel = question.yes_no {
            "The customer wants to cancel their subscription.",
            yes = "They ask to cancel, close the account or stop being billed",
            no = "They ask about something else, or only mention cancelling in passing",

            -- At or above 0.8 the verdict is "yes". At or below 0.2 it is
            -- "no". Anything in between is "unsure".
            yes_above = 0.8,
            no_below = 0.2,
        },
    }
}

-- `tactus test --mock` never contacts a provider. A mock gives each question
-- its answer in short form: for a yes or no question, a probability. Tactus
-- applies the thresholds above, so the verdict is computed the same way as
-- for a real answer.
Mocks {
    cancellation = {
        returns = { wants_to_cancel = 0.94 }
    }
}

Procedure {
    input = {
        message = field.string{required = true, description = "The customer's message"},
    },
    output = {
        verdict = field.string{required = true, description = "yes, no or unsure"},
        probability = field.number{required = true, description = "How likely the statement is true, 0 to 1"},
    },
    function(input)
        -- Calling the decision sends the evidence and every question in one
        -- request. The result has one entry per question, under its name.
        local answers = cancellation(input.message)

        return {
            verdict = answers.wants_to_cancel.verdict,
            probability = answers.wants_to_cancel.probability,
        }
    end
}

Specification([[
Feature: One yes or no question with thresholds

  Scenario: A clear cancellation request is a yes
    Given the procedure has started
    And the input message is "Please cancel my subscription before the next bill."
    When the procedure runs
    Then the procedure should complete successfully
    And the decision "cancellation" should be asked exactly 1 time
    And the output verdict should be "yes"
    And the answer "wants_to_cancel" of decision "cancellation" should be 0.94

  Scenario: A low probability is a no
    Given the procedure has started
    And the decision "cancellation" answers "wants_to_cancel" with 0.04
    And the input message is "How do I change my delivery address?"
    When the procedure runs
    Then the procedure should complete successfully
    And the output verdict should be "no"

  Scenario: The middle is its own answer
    Given the procedure has started
    And the decision "cancellation" answers "wants_to_cancel" with 0.55
    And the input message is "If this keeps happening I might have to rethink things."
    When the procedure runs
    Then the procedure should complete successfully
    And the output verdict should be "unsure"
    And the answer "wants_to_cancel" of decision "cancellation" should be "unsure"
]])
