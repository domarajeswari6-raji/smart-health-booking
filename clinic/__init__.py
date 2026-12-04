import os

from flask import Flask, jsonify, request, send_from_directory
from werkzeug.exceptions import HTTPException

from .config import Config
from .db import connect, init_db
from .errors import ApiError


def create_app(test_config=None):
    app = Flask(__name__, static_folder="static", static_url_path="/static")
    app.config.from_object(Config)
    if test_config:
        app.config.update(test_config)

    init_db(app)

    if app.config["SEED_DEMO"]:
        from .seed import seed_demo
        conn = connect(app.config["DATABASE"])
        try:
            seed_demo(conn)
        finally:
            conn.close()

    from .routes import bp
    app.register_blueprint(bp)

    @app.get("/")
    def index():
        return send_from_directory(app.static_folder, "index.html")

    @app.errorhandler(ApiError)
    def handle_api_error(err):
        return jsonify(error=err.message), err.status

    @app.errorhandler(HTTPException)
    def handle_http_error(err):
        if request.path.startswith("/api/"):
            return jsonify(error=err.description), err.code
        return err

    @app.errorhandler(Exception)
    def handle_unexpected(err):
        app.logger.exception("Unhandled error")
        if request.path.startswith("/api/"):
            return jsonify(error="Internal server error."), 500
        raise err

    # Start the reminder thread once (not in the reloader's parent process, not in tests).
    if app.config["START_SCHEDULER"] and not app.config.get("TESTING"):
        if not app.debug or os.environ.get("WERKZEUG_RUN_MAIN") == "true":
            from .reminders import start_scheduler
            start_scheduler(app)

    return app
