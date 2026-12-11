--[[
Example: The unsure branch goes to a person

A support tool has drafted a reply. Before it goes out, a decision checks it.
The verdict has three values, and each gets its own branch:
  - "yes":    send it
  - "no":     hold it
  - "unsure": ask a person, and do what they say

The middle branch is the point. Without thresholds, a 0.6 would silently
round to "yes".

To run this example (uses the mock below; the CLI asks you to approve when the check is unsure):
tactus run 10-decisions/03-unsure-goes-to-a-person.tac --param draft_reply="We are looking into it and will write back soon."

To ask the real model instead (needs TYPESAFE_API_KEY):
tactus run 10-decisions/03-unsure-goes-to-a-person.tac --real-all --param draft_reply="We are looking into it and will write back soon."

To run its specifications without a key:
tactus test 10-decisions/03-unsure-goes-to-a-person.tac --mock
]]--

reply_check = Decision {
    provider = "typesafe",
    model = "jev-1.14.0",

    questions = {
        safe_to_send = question.yes_no {
            "The reply is polite, answers the customer's question and makes no promise about refunds or dates.",
            yes_above = 0.85,
            no_below = 0.30,
        },
    }
}

-- A mock's answers can depend on the evidence. Each `when` is tried in order;
-- `returns` at the bottom is the fallback when none matches.
Mocks {
    reply_check = {
        conditional = {
            { when = { evidence = "contains: guarantee" }, returns = { safe_to_send = 0.05 } },
            { when = { evidence = "contains: soon" }, returns = { safe_to_send = 0.60 } },
        },
        returns = { safe_to_send = 0.97 },
    }
}

Procedure {
    input = {
        draft_reply = field.string{required = true, description = "The reply waiting to be sent"},
    },
    output = {
        outcome = field.string{required = true, description = "sent, sent_after_review or held"},
        verdict = field.string{required = true, description = "What the check said: yes, no or unsure"},
        asked_a_person = field.boolean{required = true},
    },
    function(input)
        local answers = reply_check(input.draft_reply)
        local verdict = answers.safe_to_send.verdict

        if verdict == "yes" then
            return { outcome = "sent", verdict = verdict, asked_a_person = false }
        end

        if verdict == "unsure" then
            -- The run pauses here until a person answers. In mock mode the
            -- answer comes from the specification.
            local approved = Human.approve({
                message = "The check was not sure about this reply. Send it?",
                artifact = input.draft_reply,
            })
            return {
                outcome = approved and "sent_after_review" or "held",
                verdict = verdict,
                asked_a_person = true,
            }
        end

        -- verdict == "no"
        return { outcome = "held", verdict = verdict, asked_a_person = false }
    end
}

Specification([[
Feature: An unsure check asks a person

  Scenario: A clearly safe reply is sent without asking anyone
    Given the procedure has started
    And the input draft_reply is "Thanks for writing. Your invoice is attached."
    When the procedure runs
    Then the procedure should complete successfully
    And the output outcome should be "sent"
    And the output asked_a_person should be false

  Scenario: An unsure reply is sent when the person approves
    Given the procedure has started
    And the human approves approval requests
    And the input draft_reply is "We are looking into it and will write back soon."
    When the procedure runs
    Then the procedure should complete successfully
    And the answer "safe_to_send" of decision "reply_check" should be "unsure"
    And the output outcome should be "sent_after_review"
    And the output asked_a_person should be true

  Scenario: An unsure reply is held when the person rejects
    Given the procedure has started
    And the human rejects approval requests
    And the input draft_reply is "We are looking into it and will write back soon."
    When the procedure runs
    Then the procedure should complete successfully
    And the output outcome should be "held"
    And the output asked_a_person should be true

  Scenario: A reply that promises a refund is held without asking anyone
    Given the procedure has started
    And the input draft_reply is "We guarantee a full refund by Friday."
    When the procedure runs
    Then the procedure should complete successfully
    And the output verdict should be "no"
    And the output outcome should be "held"
    And the output asked_a_person should be false
]])
