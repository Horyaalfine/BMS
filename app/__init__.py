from flask import Flask

from app.config import Config
from app.extensions import db, migrate, login_manager, csrf


def create_app(config_class=Config):
    app = Flask(__name__)
    app.config.from_object(config_class)

    db.init_app(app)
    migrate.init_app(app, db)
    login_manager.init_app(app)
    csrf.init_app(app)

    from app.models.tenant import User

    @login_manager.user_loader
    def load_user(user_id):
        return User.query.get(int(user_id))

    from app.blueprints.auth.routes import bp as auth_bp
    from app.blueprints.marketing.routes import bp as marketing_bp
    from app.blueprints.setup.routes import bp as setup_bp
    from app.blueprints.dashboard.routes import bp as dashboard_bp
    from app.blueprints.coa.routes import bp as coa_bp
    from app.blueprints.masters.routes import bp as masters_bp
    from app.blueprints.sales.routes import bp as sales_bp
    from app.blueprints.purchase.routes import bp as purchase_bp
    from app.blueprints.stock.routes import bp as stock_bp
    from app.blueprints.general.routes import bp as general_bp
    from app.blueprints.reports.routes import bp as reports_bp
    from app.blueprints.pipeline.routes import bp as pipeline_bp
    from app.blueprints.platform_admin.routes import bp as platform_admin_bp
    from app.blueprints.platform_admin.bootstrap_routes import bp as platform_admin_bootstrap_bp

    app.register_blueprint(auth_bp)
    app.register_blueprint(marketing_bp)
    app.register_blueprint(platform_admin_bp)
    app.register_blueprint(platform_admin_bootstrap_bp)
    csrf.exempt(platform_admin_bootstrap_bp)
    app.register_blueprint(setup_bp)
    app.register_blueprint(dashboard_bp)
    app.register_blueprint(coa_bp, url_prefix="/coa")
    app.register_blueprint(masters_bp, url_prefix="/masters")
    app.register_blueprint(sales_bp, url_prefix="/sales")
    app.register_blueprint(purchase_bp, url_prefix="/purchase")
    app.register_blueprint(stock_bp, url_prefix="/stock")
    app.register_blueprint(general_bp, url_prefix="/general")
    app.register_blueprint(reports_bp, url_prefix="/reports")
    app.register_blueprint(pipeline_bp, url_prefix="/pipeline")

    @app.context_processor
    def inject_globals():
        from flask_login import current_user
        company = None
        default_vat = 0
        active_subsidiary = None
        subsidiary_list = []
        if current_user.is_authenticated:
            company = current_user.company
            if company and company.vat_rate is not None:
                default_vat = company.vat_rate
            from app.services import subsidiary_service
            active_subsidiary = subsidiary_service.active_subsidiary()
            subsidiary_list = subsidiary_service.list_subsidiaries(current_user.company_id)
        return {
            "current_company": company, "default_vat": default_vat,
            "current_subsidiary": active_subsidiary, "subsidiary_list": subsidiary_list,
        }

    @app.cli.command("seed-demo")
    def seed_demo():
        """Create a demo company + admin user for local testing."""
        from app.services.bootstrap import create_demo_company
        create_demo_company()
        print("Demo company created: admin@demo.local / password123")

    return app
