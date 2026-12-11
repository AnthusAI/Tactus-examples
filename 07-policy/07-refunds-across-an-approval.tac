--[[
Example: the whole-order refund cap across a pause for a person

The procedure itself, with no model, refunds an order twice, asks a person
whether to refund it a third time, and pauses until they answer. The operator's
policy, policies/whole-order-refund-cap.dw, stops refunds once 200.00 has gone
to one order, and that total still counts the two refunds made before the pause,
even when the run resumes hours later. This is the procedure the durable Lambda
walkthrough in deploy/aws-cdk/README.md deploys.

To run this example:
tactus run 07-policy/07-refunds-across-an-approval.tac --policy 07-policy/policies/whole-order-refund-cap.dw

To run its specifications without a model:
tactus test 07-policy/07-refunds-across-an-approval.tac --mock
]]--

refund = Tool {
    description = "Refund part of an order. The amount is in whole cents.",
    input = {
        order_id = field.string{required = true},
        amount_in_cents = field.integer{required = true}
    },
    function(arguments)
        return "Refunded " .. arguments.amount_in_cents .. " cents on order " .. arguments.order_id
    end
}

Policy([[
@id("baseline")
permit (principal, action, resource);
]])

Procedure {
    input = {
        order_id = field.string{default = "A100"},
        refund_in_cents = field.integer{default = 10000}
    },
    output = {
        approved = field.boolean{required = true},
        refunds_made = field.integer{required = true},
        last_refund_result = field.string{required = true}
    },
    function(input)
        local refunds_made = 0
        local last_refund_result = "no refund was attempted"

        local function try_refund()
            local succeeded, result = pcall(function()
                return refund({order_id = input.order_id, amount_in_cents = input.refund_in_cents})
            end)
            if succeeded then
                refunds_made = refunds_made + 1
            end
            last_refund_result = tostring(result)
        end

        try_refund()
        try_refund()

        local approved = Human.approve("Refund order " .. input.order_id .. " once more?")
        if approved then
            try_refund()
        end

        return {
            approved = approved,
            refunds_made = refunds_made,
            last_refund_result = last_refund_result
        }
    end
}

Specifications([[
Feature: The whole-order cap counts refunds made before a pause

  Scenario: The third refund is denied after the approval
    Given the operator policy "policies/whole-order-refund-cap.dw"
    And the human answers approval requests only after the procedure resumes
    When the procedure runs
    Then the procedure should be waiting for a person
    When the procedure resumes
    Then the procedure should complete successfully
    And the output refunds_made should be 2
    And the refund action should be denied by policy rule "whole_order_cap"

  Scenario: A rejected approval makes no third attempt
    Given the operator policy "policies/whole-order-refund-cap.dw"
    And the human rejects approval requests
    When the procedure runs
    Then the procedure should complete successfully
    And the output approved should be false
    And the output refunds_made should be 2

  Scenario: A smaller refund size leaves room for the third refund
    Given the operator policy "policies/whole-order-refund-cap.dw"
    And the input refund_in_cents is 5000
    And the human answers approval requests only after the procedure resumes
    When the procedure runs
    Then the procedure should be waiting for a person
    When the procedure resumes
    Then the output refunds_made should be 3
]])
