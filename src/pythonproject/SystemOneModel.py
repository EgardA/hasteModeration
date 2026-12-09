import os
from dotenv import load_dotenv
from langchain_core.runnables import RunnableLambda
from langchain_openrouter import ChatOpenRouter
from openrouter import OpenRouter

load_dotenv()

or_client = OpenRouter(api_key=os.getenv("OPENROUTER_API_KEY", ""))
chat_model = ChatOpenRouter(model="openrouter/free", temperature=0)


def route_query(user_text: str) -> str:
    decision = or_client.alpha.decisions.create(
        model="perplexity/pplx-decider-v1.3:free",
        state=user_text,
        questions={
            "is_coding": {
                "type": "noul",
                "instructions": "Is the user asking for code or debugging help?",
                "criteria": {
                    "true": "The request involves programming, code, or software errors.",
                    "false": "General question or non-coding topic.",
                },
            }
        },
    )

    answer = decision.answers["is_coding"]
    is_coding_prob = answer.noul

    if is_coding_prob <= 0.7:
        return "Not coding, probability at: " + str(is_coding_prob)

    prefix = "Respond with concise, runnable Python code: " + user_text
    return chat_model.invoke(prefix).content


pipeline = RunnableLambda(route_query)
print(pipeline.invoke("How do I python?"))