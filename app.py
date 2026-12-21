"""Flask application factory for ExamPlify backend."""

import logging
from flask import Flask, jsonify
from flask_cors import CORS

from config import Config
from routes.auth_routes import auth_bp
from routes.quiz_routes import quiz_bp
from routes.results_routes import results_bp
from routes.scheduler_routes import scheduler_bp
from routes.study_routes import study_bp

_WEAK_SECRETS = {
    "",
    "examplify-dev-secret-change-me",
    "change-this-to-a-strong-random-secret",
}


def create_app(test_config: dict | None = None) -> Flask:
    """Create and configure the Flask application instance."""
    app = Flask(__name__)
    app.config.from_object(Config)

    if test_config:
        app.config.update(test_config)

    if app.config.get("IS_PRODUCTION") and not app.config.get("TESTING"):
        if (app.config.get("SECRET_KEY") or "").strip() in _WEAK_SECRETS:
            raise RuntimeError("SECRET_KEY must be set to a strong secret in production.")

    if not logging.getLogger().handlers:
        logging.basicConfig(
            level=logging.INFO,
            format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
        )

    allowed_origins = [
        origin.strip().rstrip("/")
        for origin in str(app.config.get("FRONTEND_ORIGIN", "")).split(",")
        if origin.strip()
    ]
    CORS(
        app,
        resources={r"/api/*": {"origins": allowed_origins or ["http://localhost:5173"]}},
        supports_credentials=True,
    )

    app.register_blueprint(auth_bp)
    app.register_blueprint(study_bp)
    app.register_blueprint(scheduler_bp)
    app.register_blueprint(quiz_bp)
    app.register_blueprint(results_bp)

    @app.get("/api/health")
    def health_check():
        return jsonify({"status": "ok", "app": "ExamPlify"}), 200

    return app


app = create_app()

if __name__ == "__main__":
    app.run(
        host=Config.FLASK_HOST,
        port=Config.FLASK_PORT,
        debug=Config.FLASK_DEBUG,
    )
