"""Flask application factory for ExamPlify backend."""

from flask import Flask, jsonify
from flask_cors import CORS

from config import Config
from routes.auth_routes import auth_bp
from routes.quiz_routes import quiz_bp
from routes.results_routes import results_bp
from routes.scheduler_routes import scheduler_bp
from routes.study_routes import study_bp


def create_app(test_config: dict | None = None) -> Flask:
    """Create and configure the Flask application instance."""
    app = Flask(__name__)
    app.config.from_object(Config)

    if test_config:
        app.config.update(test_config)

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
