from clinic import create_app

app = create_app()

if __name__ == "__main__":
    # use_reloader=False keeps a single reminder scheduler thread.
    app.run(host="127.0.0.1", port=5000, debug=False, use_reloader=False)
