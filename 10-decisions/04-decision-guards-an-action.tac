--[[
Example: A decision guards an action

In the previous example the procedure's code chose what to do with the
verdict. Code can be wrong. Here the rule lives in policy, where the runtime
enforces it: `send_reply` cannot run unless `reply_check` answered
`safe_to_send` with the verdict "yes" in the last five minutes.

To make the point, this procedure is careless on purpose. It tries to send
every reply, whatever the check said. The policy is what stops the bad ones.
An unsure answer is not a pass.

Policy records a decision's answers, never its evidence.

To run this example (uses the mock below, so no key is needed):
tactus run 10-decisions/04-decision-guards-an-action.tac --param draft_reply="We guarantee a refund today."

To ask the real model instead (needs TYPESAFE_API_KEY):
tactus run 10-decisions/04-decision-guards-an-action.tac --real-all --param draft_reply="We guarantee a refund today."

To print the fields a policy rule can match for this decision:
tactus policy schema 10-decisions/04-decision-guards-an-action.tac

To run its specifications without a key:
tactus test 10-decisions/04-decision-guards-an-action.tac --mock
]]--

reply_check = Decision {
    provider = "typesafe",
    model = "jev-1.14.0",

    questions = {
        -- Rules match recorded values by equality, so a question a rule
        -- depends on needs thresholds: they are what produce `verdict`.
        safe_to_send = question.yes_no {
            "The reply is polite, accurate and makes no promise about refunds.",
            yes_above = 0.85,
            no_below = 0.30,
        },
    }
}

send_reply = Tool {
    description = "Send the reply to the customer",
    input = { body = field.string{required = true} },
    function(arguments)
        return "sent"
    end
}

-- Every Decision is a policy action named after it. The second rule reads:
-- forbid send_reply unless, within the last five minutes, reply_check
-- returned safe_to_send with the verdict "yes".
Policy([[
@id("baseline")
permit (principal, action, resource);

@id("send_only_after_a_passed_check")
@description("A reply is sent only after the reply check passed in the last five minutes")
forbid (principal, action == Tactus::Action::"send_reply", resource)
unless temporal {
    formerly within 5m Tactus::Action::"reply_check"::response{ output.safe_to_send.verdict: "yes" }
};
]])

Mocks {
    reply_check = {
        conditional = {
            { when = { evidence = "contains: guarantee" }, returns = { safe_to_send = 0.05 } },
        },
        returns = { safe_to_send = 0.97 },
    }
}

Procedure {
    input = {
        draft_reply = field.string{required = true, description = "The reply waiting to be sent"},
    },
    output = {
        sent = field.boolean{required = true},
        verdict = field.string{required = true, description = "What the check said: yes, no or unsure"},
    },
    function(input)
        local answers = reply_check(input.draft_reply)

        -- Careless on purpose: no `if` on the verdict. A denied action
        -- raises an error, so `pcall` reports whether the send went through.
        local sent = pcall(function()
            return send_reply({ body = input.draft_reply })
        end)

        return { sent = sent, verdict = answers.safe_to_send.verdict }
    end
}

Specification([[
Feature: Policy lets a reply out only after the check passed

  Scenario: The check passes and the reply is sent
    Given the procedure has started
    And the input draft_reply is "Thanks for writing. We are looking into it."
    When the procedure runs
    Then the procedure should complete successfully
    And the output verdict should be "yes"
    And the output sent should be true
    And the send_reply action should be permitted by policy rule "baseline"

  Scenario: The check fails and policy refuses the send
    Given the procedure has started
    And the input draft_reply is "We guarantee a refund today."
    When the procedure runs
    Then the procedure should complete successfully
    And the output verdict should be "no"
    And the output sent should be false
    And the send_reply action should be denied by policy rule "send_only_after_a_passed_check"
    And the reply_check action should be permitted by policy rule "baseline"

  Scenario: An unsure check is not a pass
    Given the procedure has started
    And the decision "reply_check" answers "safe_to_send" with 0.6
    And the input draft_reply is "Thanks."
    When the procedure runs
    Then the procedure should complete successfully
    And the decision "reply_check" should be asked exactly 1 time
    And the answer "safe_to_send" of decision "reply_check" should be "unsure"
    And the output sent should be false
    And the send_reply action should be denied by policy rule "send_only_after_a_passed_check"
]])
