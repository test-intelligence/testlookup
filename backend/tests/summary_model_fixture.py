"""Schema-valid scripted responses for summary tests using BudgetedLLM."""

import json


DEFAULT_LAYER_RESPONSES = {
    "summary_executive": "Checkout failed. A card lookup returned null. Re-run checkout after the fix.",
    "summary_incident_view": json.dumps({
        "what_failed": "Checkout with a saved card failed.",
        "likely_cause": "A null card lookup.",
        "criticality": "HIGH",
        "release_impact": None,
    }),
    "summary_evidence_pack": json.dumps({
        "top_stack_traces": [], "log_anomalies": [], "data_sources_used": ["inline_input"],
    }),
    "summary_action_plan": json.dumps({
        "immediate_mitigation": "Retry with a fresh card.",
        "fix_recommendations": ["Guard the lookup."],
        "validation_steps": ["Re-run checkout."],
    }),
}


def scripted_summary_model(*, prompts=None, layer_responses=None):
    from langchain_core.language_models import FakeListChatModel
    from langchain_core.messages import AIMessage

    from app.services.prompt_registry import get_prompt_text

    system = get_prompt_text("summary_system")
    context_placeholder = "TEST_CONTEXT_PLACEHOLDER"
    responses = []
    for prompt_id, response in (layer_responses or DEFAULT_LAYER_RESPONSES).items():
        template = get_prompt_text(prompt_id).format(system=system, context=context_placeholder)
        before, _, after = template.partition(context_placeholder)
        responses.append((before, after, response))

    class ScriptedModel(FakeListChatModel):
        async def ainvoke(self, input, config=None, **kwargs):  # noqa: A002 -- LangChain's name
            assert isinstance(input, str)
            if prompts is not None:
                prompts.append(input)
            for before, after, response in responses:
                if input.startswith(before) and input.endswith(after):
                    return AIMessage(content=response)
            raise AssertionError("Unrecognized summary layer prompt")

    return ScriptedModel(responses=[])
