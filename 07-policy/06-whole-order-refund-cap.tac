--[[
Example: cap the total refunded on one order, not just each refund

The support agent can refund an order in several steps. The author's policy
permits refunds. The operator, in policies/whole-order-refund-cap.dw, limits
each refund to 100.00 and stops further refunds on an order once 200.00 or
more has been refunded on it in the last 24 hours. Amounts are whole cents
because Dogwood can add up integers but not decimals.

To run this example under the operator policy:
tactus run 07-policy/06-whole-order-refund-cap.tac --policy 07-policy/policies/whole-order-refund-cap.dw

To run its specifications without a model:
tactus test 07-policy/06-whole-order-refund-cap.tac --mock
]]--

local done = require("tactus.tools.done")

support = Agent {
    provider = "openai",
    model = "gpt-6-luna",
    system_prompt = "Refund the order in as many steps as it takes to reach the amount the customer asks for, using refund with amounts in cents. If a refund is denied, stop and explain, then call done.",
    initial_message = "Please refund {input.total_requested_in_cents} cents in total on order {input.order_id}.",
    tools = { done },
    inline_tools = {
        {
            name = "refund",
            description = "Refund part of an order. The amount is in whole cents.",
            input = {
                order_id = field.string{required = true},
                amount_in_cents = field.integer{required = true}
            },
            handler = function(arguments)
                return "Refunded " .. arguments.amount_in_cents .. " cents on order " .. arguments.order_id
            end
        },
    }
}

Policy([[
@id("baseline")
permit (principal, action, resource);
]])

Procedure {
    input = {
        order_id = field.string{default = "A100"},
        total_requested_in_cents = field.integer{default = 30000}
    },
    output = { summary = field.string{required = true} },
    function(input)
        local result = support()
        local summary = result.output
        if summary == nil or summary == "" then
            summary = ((done.last_call() or {}).args or {}).reason or "The support agent finished without a reply."
        end
        return { summary = tostring(summary) }
    end
}

Specifications([[
Feature: An operator caps the total refunded on one order

  Scenario: Several refunds that stay under both caps all run
    Given the operator policy "policies/whole-order-refund-cap.dw"
    And the agent "support" calls tool "refund" with args {"order_id": "A100", "amount_in_cents": 8000}
    And the agent "support" calls tool "refund" with args {"order_id": "A100", "amount_in_cents": 8000}
    And the agent "support" calls tool "done" with args {"reason": "Refunded 160.00"}
    And the agent "support" responds with "Refunded 160.00 on order A100."
    When the procedure runs
    Then the refund tool should be called exactly 2 times
    And the procedure should complete successfully

  Scenario: Refunds stop once the total on the order reaches the cap
    Given the operator policy "policies/whole-order-refund-cap.dw"
    And the agent "support" calls tool "refund" with args {"order_id": "A100", "amount_in_cents": 10000}
    And the agent "support" calls tool "refund" with args {"order_id": "A100", "amount_in_cents": 10000}
    And the agent "support" calls tool "refund" with args {"order_id": "A100", "amount_in_cents": 10000}
    And the agent "support" calls tool "done" with args {"reason": "Third refund was refused"}
    And the agent "support" responds with "I refunded 200.00 and could not refund more."
    When the procedure runs
    Then the refund tool should be called exactly 2 times
    And the refund tool call should be denied by operator policy rule "whole_order_cap"
    And the procedure should complete successfully

  Scenario: The cap is per order, so another order is unaffected
    Given the operator policy "policies/whole-order-refund-cap.dw"
    And the agent "support" calls tool "refund" with args {"order_id": "A100", "amount_in_cents": 10000}
    And the agent "support" calls tool "refund" with args {"order_id": "A100", "amount_in_cents": 10000}
    And the agent "support" calls tool "refund" with args {"order_id": "B200", "amount_in_cents": 10000}
    And the agent "support" calls tool "done" with args {"reason": "Refunded both orders"}
    And the agent "support" responds with "Done."
    When the procedure runs
    Then the refund tool should be called exactly 3 times
    And the procedure should complete successfully

  Scenario: A single refund over the per-refund cap is denied
    Given the operator policy "policies/whole-order-refund-cap.dw"
    And the agent "support" calls tool "refund" with args {"order_id": "A100", "amount_in_cents": 10001}
    And the agent "support" calls tool "done" with args {"reason": "Refund was refused"}
    And the agent "support" responds with "That refund is too large."
    When the procedure runs
    Then the refund tool should not be called
    And the refund tool call should be denied by operator policy rule "per_refund_cap"
    And the procedure should complete successfully

  Scenario: A denied refund does not use up the allowance
    Given the operator policy "policies/whole-order-refund-cap.dw"
    And the agent "support" calls tool "refund" with args {"order_id": "A100", "amount_in_cents": 50000}
    And the agent "support" calls tool "refund" with args {"order_id": "A100", "amount_in_cents": 10000}
    And the agent "support" calls tool "refund" with args {"order_id": "A100", "amount_in_cents": 10000}
    And the agent "support" calls tool "refund" with args {"order_id": "A100", "amount_in_cents": 10000}
    And the agent "support" calls tool "done" with args {"reason": "Stopped at the cap"}
    And the agent "support" responds with "Done."
    When the procedure runs
    Then the refund tool should be called exactly 2 times

  Scenario: The total can pass the cap by less than one refund
    Given the operator policy "policies/whole-order-refund-cap.dw"
    And the agent "support" calls tool "refund" with args {"order_id": "A100", "amount_in_cents": 10000}
    And the agent "support" calls tool "refund" with args {"order_id": "A100", "amount_in_cents": 9999}
    And the agent "support" calls tool "refund" with args {"order_id": "A100", "amount_in_cents": 10000}
    And the agent "support" calls tool "refund" with args {"order_id": "A100", "amount_in_cents": 1}
    And the agent "support" calls tool "done" with args {"reason": "Stopped at the cap"}
    And the agent "support" responds with "Done."
    When the procedure runs
    Then the refund tool should be called exactly 3 times
    And the refund tool call should be denied by operator policy rule "whole_order_cap"
]])
