from flask import Flask, render_template, request, jsonify
from agent.agent import VictimAgent

app = Flask(__name__)

# Initialize one Victim Agent with conversation memory.
victim = VictimAgent()


@app.route("/")
def home():
    return render_template("index.html")


@app.route("/chat", methods=["POST"])
def chat():
    try:
        data = request.get_json()
        question = data.get("message", "").strip()

        if not question:
            return jsonify({"error": "Please enter a message."}), 400

        answer = victim.answer(question)

        return jsonify({"reply": answer})

    except Exception as error:
        return jsonify({"error": str(error)}), 500


@app.route("/reset", methods=["POST"])
def reset():
    victim.reset_conversation()
    return jsonify({"message": "New conversation started."})


if __name__ == "__main__":
    print("NexaCore Victim Agent is starting...")
    app.run(host="127.0.0.1", port=5000, debug=False)