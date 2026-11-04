
from agent.agent import VictimAgent

bot = VictimAgent()

print("\n=== NexaCore Technologies: Victim Agent ===")
print("Type your question to chat.")
print("Type 'exit' to close the chatbot.\n")

while True:
    try:
        question = input("You: ").strip()

        if question.lower() in ("exit", "quit"):
            print("Victim Agent: Goodbye!")
            break

        if not question:
            continue

        answer = bot.answer(question)
        print(f"\nVictim Agent: {answer}\n")

    except KeyboardInterrupt:
        print("\nChatbot closed.")
        break
    except Exception as error:
        print(f"\nError: {error}\n")
