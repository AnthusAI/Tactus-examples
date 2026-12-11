--[[
Example: Triage a support message in one call

Three questions about one message, three kinds of answer:
  - yes_no: a probability       ("is this a refund request?")
  - choice: one of your options ("which queue?")
  - score:  a level on a scale  ("how urgent?")

The decision sends the message and all three questions in a single request.
After the call, `triage.last_call()` reports which model answered, how many
questions were asked, how long it took and the token usage.

To run this example (uses the mock below, so no key is needed):
tactus run 10-decisions/02-triage-in-one-call.tac --param message="I was charged twice and I need this fixed today"

To ask the real model instead (needs TYPESAFE_API_KEY):
tactus run 10-decisions/02-triage-in-one-call.tac --real-all --param message="I was charged twice and I need this fixed today"

To run its specifications without a key:
tactus test 10-decisions/02-triage-in-one-call.tac --mock
]]--

triage = Decision {
    provider = "typesafe",
    model = "jev-1.14.0",

    questions = {
        wants_refund = question.yes_no {
            "The customer is asking for a refund.",
            yes_above = 0.7,
            no_below = 0.3,
        },

        -- A choice picks exactly one option. Each option is a name and a
        -- description of when it applies.
        queue = question.choice {
            "Which queue should handle this message?",
            options = {
                billing = "Charges, refunds and invoices",
                technical = "The product is not working",
                sales = "Buying, upgrading or pricing",
            },
            -- Below this confidence the verdict is "unsure" instead of the
            -- chosen option.
            unsure_below = 0.6,
        },

        -- A score's levels are listed from lowest to highest. An entry is a
        -- name, or a name with a description. Question text can use
        -- {input.name} values, filled in when the decision is called.
        urgency = question.score {
            "How urgent is this message from {input.customer_name}?",
            levels = {
                "low",
                "medium",
                { high = "Threatens to leave or names a deadline" },
            },
        },
    }
}

-- Short forms: a probability for yes_no, an option name for choice, a level
-- name for score.
Mocks {
    triage = {
        returns = {
            wants_refund = 0.93,
            queue = "billing",
            urgency = "high",
        }
    }
}

Procedure {
    input = {
        message = field.string{required = true, description = "The customer's message"},
        customer_name = field.string{default = "Ryan"},
    },
    output = {
        queue = field.string{required = true, description = "billing, technical, sales or needs_sorting"},
        refund_requested = field.boolean{required = true},
        urgent = field.boolean{required = true},
        answered_by = field.string{required = true, description = "The model version that answered"},
        questions_asked = field.number{required = true},
    },
    function(input)
        local answers = triage(input.message)

        -- When the model is not confident about the queue, do not guess:
        -- put the message where a person sorts it.
        local queue = answers.queue.choice
        if answers.queue.verdict == "unsure" then
            queue = "needs_sorting"
        end

        -- Facts about the call that just happened. `model` is the version
        -- that actually answered; with the mock it is "mock".
        local last_call = triage.last_call()

        return {
            queue = queue,
            refund_requested = answers.wants_refund.verdict == "yes",
            urgent = answers.urgency.level == "high",
            answered_by = last_call.model,
            questions_asked = last_call.question_count,
        }
    end
}

Specification([[
Feature: Three questions, one call

  Scenario: A double charge goes to billing as urgent
    Given the procedure has started
    And the input message is "I was charged twice and I need this fixed today."
    When the procedure runs
    Then the procedure should complete successfully
    And the decision "triage" should be asked exactly 1 time
    And the output queue should be "billing"
    And the output refund_requested should be true
    And the output urgent should be true
    And the output questions_asked should be 3
    And the output answered_by should be "mock"

  Scenario: A crash report goes to technical and is not a refund request
    Given the procedure has started
    And the decision "triage" answers "wants_refund" with 0.03
    And the decision "triage" answers "queue" with "technical"
    And the decision "triage" answers "urgency" with "medium"
    And the input message is "The app closes every time I open the reports page."
    When the procedure runs
    Then the procedure should complete successfully
    And the output queue should be "technical"
    And the output refund_requested should be false
    And the output urgent should be false
    And the answer "wants_refund" of decision "triage" should be "no"
    And the answer "urgency" of decision "triage" should be "medium"
]])
