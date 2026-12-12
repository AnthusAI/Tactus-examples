--[[
Example: Questions added at run time, and evidence with named parts

Some checks are only known when the procedure runs. A support team keeps a
list of house rules for replies, and the list changes more often than the
procedure does. This example declares one question in the block (tone), then
builds one yes or no question per house rule and adds them when the decision
is called. All of them are answered in the same call.

The evidence is a table of named parts instead of one string, so the model
sees which part is the reply and which is the customer's account.

To run this example (uses the mock below, so no key is needed):
tactus run 10-decisions/05-run-time-questions.tac --param reply="We guarantee a refund by Friday."

To ask the real model instead (needs OPENAI_API_KEY):
tactus run 10-decisions/05-run-time-questions.tac --real-all --param reply="We guarantee a refund by Friday."

To run its specifications without a key:
tactus test 10-decisions/05-run-time-questions.tac --mock
]]--

-- This block uses OpenAI's Decisions API. Switching a decision between
-- providers is these two lines; nothing else in the file changes.
compliance = Decision {
    provider = "openai",
    model = "gpt-6-luna",

    questions = {
        tone = question.score {
            "How professional is this reply to {input.customer_name}?",
            levels = { "careless", "acceptable", "professional" },
            unsure_below = 0.5,
        },
    }
}

-- A mock must answer every question the call asks, the added ones too.
-- The table form sets specific fields: here a fractional score with low
-- confidence, which the `unsure_below` threshold turns into "unsure".
Mocks {
    compliance = {
        conditional = {
            {
                when = { evidence = "contains: guarantee" },
                returns = {
                    tone = "professional",
                    promises_refund = 0.96,
                    names_a_date = 0.91,
                    blames_customer = 0.02,
                },
            },
        },
        returns = {
            tone = { score = 1.4, confidence = 0.2 },
            promises_refund = 0.02,
            names_a_date = 0.03,
            blames_customer = 0.01,
        },
    }
}

Procedure {
    input = {
        reply = field.string{required = true, description = "The reply to check"},
        customer_name = field.string{default = "Ryan"},
        plan = field.string{default = "pro"},
    },
    output = {
        tone = field.string{required = true, description = "The nearest level: careless, acceptable or professional"},
        tone_verdict = field.string{required = true, description = "The level, or unsure when confidence is low"},
        broken_rules = field.number{required = true, description = "How many house rules the reply breaks"},
        questions_asked = field.number{required = true},
    },
    function(input)
        -- In a real system this list would come from a settings file or a
        -- database. Each entry becomes one yes or no question.
        local house_rules = {
            promises_refund = "The reply promises a refund.",
            names_a_date = "The reply commits to a specific date.",
            blames_customer = "The reply blames the customer for the problem.",
        }

        local rule_questions = {}
        for rule_name, statement in pairs(house_rules) do
            rule_questions[rule_name] = question.yes_no { statement, yes_above = 0.5 }
        end

        -- First value: the evidence, as named parts.
        -- Second value: the questions to add to the block's own.
        local answers = compliance(
            { reply = input.reply, account = { plan = input.plan, open_orders = { 1041, 1077 } } },
            { questions = rule_questions }
        )

        local broken_rules = 0
        for rule_name, _ in pairs(house_rules) do
            if answers[rule_name].verdict == "yes" then
                broken_rules = broken_rules + 1
            end
        end

        return {
            tone = answers.tone.level,
            tone_verdict = answers.tone.verdict,
            broken_rules = broken_rules,
            questions_asked = compliance.last_call().question_count,
        }
    end
}

Specification([[
Feature: House rules checked with run-time questions

  Scenario: A plain reply breaks no rule, but its tone is uncertain
    Given the procedure has started
    And the input reply is "Thanks for writing. We are looking into it."
    When the procedure runs
    Then the procedure should complete successfully
    And the decision "compliance" should be asked exactly 1 time
    And the output questions_asked should be 4
    And the output broken_rules should be 0
    And the output tone should be "acceptable"
    And the output tone_verdict should be "unsure"

  Scenario: A promise with a date breaks two rules
    Given the procedure has started
    And the input reply is "We guarantee a refund by Friday."
    When the procedure runs
    Then the procedure should complete successfully
    And the output broken_rules should be 2
    And the output tone should be "professional"
    And the output tone_verdict should be "professional"
]])
