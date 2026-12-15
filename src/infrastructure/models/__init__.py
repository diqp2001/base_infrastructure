#src/infrastructure/models/__init__.py
"""
SQLAlchemy Model Registry for Base Infrastructure

This module provides the DeclarativeBase and imports all models to ensure they are
registered with SQLAlchemy's class registry for string relationship resolution.

IMPORTANT: All models MUST be imported here to be available for relationships.
"""

from sqlalchemy.orm import DeclarativeBase

class ModelBase(DeclarativeBase):
    """Base class for all ORM models"""
    pass

# =============================================================================
# MODEL REGISTRATION - Required for SQLAlchemy string relationship resolution
# =============================================================================

# FinancialEntityModel must be first — it is the root of both FinancialAsset and Portfolio
from src.infrastructure.models.finance.financial_entity import FinancialEntityModel

# Core geographical and organizational models (no dependencies)
# Geographic models
from src.infrastructure.models.finance.financial_assets.derivative.option.company_share_portfolio_option import CompanySharePortfolioOptionModel
from src.infrastructure.models.continent import ContinentModel
from src.infrastructure.models.country import CountryModel
from src.infrastructure.models.industry import IndustryModel
from src.infrastructure.models.sector import SectorModel

# Financial infrastructure (depends on geographical models)
from src.infrastructure.models.finance.exchange import ExchangeModel
from src.infrastructure.models.finance.company import CompanyModel

# Financial statements (depends on company)
from src.infrastructure.models.finance.financial_statements.financial_statement import FinancialStatementModel
from src.infrastructure.models.finance.financial_statements.balance_sheet import BalanceSheetModel
from src.infrastructure.models.finance.financial_statements.income_statement import IncomeStatementModel
from src.infrastructure.models.finance.financial_statements.cash_flow_statement import CashFlowStatementModel


# Basic financial assets (depends on exchange/company)
from src.infrastructure.models.finance.financial_assets.financial_asset import FinancialAssetModel
from src.infrastructure.models.finance.financial_assets.index import IndexModel
from src.infrastructure.models.finance.financial_assets.crypto import CryptoModel
from src.infrastructure.models.finance.financial_assets.currency import CurrencyModel
from src.infrastructure.models.finance.financial_assets.cash import CashModel
from src.infrastructure.models.finance.financial_assets.commodity import CommodityModel
from src.infrastructure.models.finance.financial_assets.security import SecurityModel
from src.infrastructure.models.finance.financial_assets.equity import EquityModel

# Share-based assets (depends on exchange/company)
from src.infrastructure.models.finance.financial_assets.share import ShareModel
from src.infrastructure.models.finance.financial_assets.company_share import CompanyShareModel
from src.infrastructure.models.finance.financial_assets.etf_share import ETFShareModel

# Complex financial instruments
from src.infrastructure.models.finance.financial_assets.bond import BondModel
from src.infrastructure.models.finance.financial_assets.derivative.option.options import OptionsModel
from src.infrastructure.models.finance.financial_assets.derivative.option.company_share_option import CompanyShareOptionModel
from src.infrastructure.models.finance.financial_assets.derivative.option.etf_share_option import ETFShareOptionModel
from src.infrastructure.models.finance.financial_assets.derivative.option.index_future_option import IndexFutureOptionModel
from src.infrastructure.models.finance.financial_assets.derivative.future.future import FutureModel
from src.infrastructure.models.finance.financial_assets.derivative.future.index_future import IndexFutureModel
from src.infrastructure.models.finance.financial_assets.derivative.derivatives import DerivativeModel
from src.infrastructure.models.finance.financial_assets.derivative.forward_contract import (
    ForwardContractModel
)
from src.infrastructure.models.factor.factor import FactorModel
from src.infrastructure.models.factor.factor_value import FactorValueModel
from src.infrastructure.models.factor.factor_value_provenance import FactorValueProvenanceModel, FactorValueLineageModel
from src.infrastructure.models.factor.factor_dependency import FactorDependencyModel

# Investment Universe and ML models (must come after FactorModel for FK resolution)
from src.infrastructure.models.universe.universe import UniverseModel, InvestmentUniverseModel
from src.infrastructure.models.universe.universe_financial_asset import UniverseFinancialAssetModel
from src.infrastructure.models.universe.universe_factor import UniverseFactorModel
from src.infrastructure.models.universe.universe_constituent import UniverseConstituentModel
from src.infrastructure.models.ml.ml_model import MLModelModel
from src.infrastructure.models.ml.model_feature import ModelFeatureModel
from src.infrastructure.models.ml.model_training import ModelTrainingModel
from src.infrastructure.models.ml.training_metric import TrainingMetricModel
from src.infrastructure.models.ml.model_artifact import ModelArtifactModel
# Research experiments (the investigations strategy evaluations belong to)
from src.infrastructure.models.research.research_experiment import ResearchExperimentModel  # noqa: F401
# Strategies (one row per version) and their experiments
from src.infrastructure.models.strategy.strategy import (
    StrategyModel, StrategyParameterModel, StrategyParameterValueModel, StrategyExperimentModel,
)
# Swap instruments
from src.infrastructure.models.finance.financial_assets.derivative.swap.swap import SwapModel
from src.infrastructure.models.finance.financial_assets.derivative.swap.swap_leg import SwapLegModel

# Portfolio and holdings (depends on all asset types)
from src.infrastructure.models.finance.portfolio.portfolio import PortfolioModel
from src.infrastructure.models.finance.portfolio.derivative_portfolio import DerivativePortfolioModel
from src.infrastructure.models.finance.portfolio.company_share_portfolio import CompanySharePortfolioModel
from src.infrastructure.models.finance.portfolio.company_share_option_portfolio import CompanyShareOptionPortfolioModel
from src.infrastructure.models.finance.portfolio.etf_share_option_portfolio import ETFShareOptionPortfolioModel
from src.infrastructure.models.finance.portfolio.company_share_portfolio_option_portfolio import CompanySharePortfolioOptionPortfolioModel
from src.infrastructure.models.finance.position import PositionModel
from src.infrastructure.models.finance.market_data import MarketDataModel
from src.infrastructure.models.finance.instrument import InstrumentModel

# Currency portfolio models (must come before holding models that reference them)
from src.infrastructure.models.finance.portfolio.currency_portfolio import CurrencyPortfolioModel
from src.infrastructure.models.finance.holding.currency_portfolio_holding import CurrencyPortfolioHoldingModel
from src.infrastructure.models.finance.holding.currency_portfolio_portfolio_holding import CurrencyPortfolioPortfolioHoldingModel

# Holding models
from src.infrastructure.models.finance.holding.holding import HoldingModel
from src.infrastructure.models.finance.holding.portfolio_holding import PortfolioHoldingsModel
from src.infrastructure.models.finance.holding.security_holding import SecurityHoldingModel
from src.infrastructure.models.finance.holding.company_share_portfolio_holding import CompanySharePortfolioHoldingModel
from src.infrastructure.models.finance.holding.company_share_option_portfolio_holding import CompanyShareOptionPortfolioHoldingModel
from src.infrastructure.models.finance.holding.etf_share_option_portfolio_holding import ETFShareOptionPortfolioHoldingModel
from src.infrastructure.models.finance.holding.company_share_portfolio_option_portfolio_holding import CompanySharePortfolioOptionPortfolioHoldingModel
from src.infrastructure.models.finance.holding.company_share_portfolio_portfolio_holding import CompanySharePortfolioPortfolioHoldingModel
from src.infrastructure.models.finance.holding.company_share_option_portfolio_portfolio_holding import CompanyShareOptionPortfolioPortfolioHoldingModel
from src.infrastructure.models.finance.holding.etf_share_option_portfolio_portfolio_holding import ETFShareOptionPortfolioPortfolioHoldingModel
from src.infrastructure.models.finance.holding.derivative.derivative_portfolio_holding import DerivativePortfolioHoldingModel

# Account, Order, and Transaction models
from src.infrastructure.models.finance.account import AccountModel
from src.infrastructure.models.finance.order.order import OrderModel
from src.infrastructure.models.finance.order.broker_order import BrokerOrderModel, BrokerExecutionModel, TradingDiscrepancyModel
from src.infrastructure.models.finance.order.trading_control import TradingControlModel
from src.infrastructure.models.finance.order.trading_decision import TradingDecisionModel  # noqa: F401  (registers the table)
from src.infrastructure.models.finance.order.cash_snapshot import CashSnapshotModel  # noqa: F401  (registers the table)
from src.infrastructure.models.finance.transaction.transaction import TransactionModel

# Backtest / model registry / time-series tables (were registered only when a repository module
# happened to import them, so create_all on a fresh database could miss them)
from src.infrastructure.models.backtest.backtest import BacktestModel
from src.infrastructure.models.backtest.backtest_factor_backtest import BacktestFactorBacktestModel
from src.infrastructure.models.backtest.model import ModelModel
import src.infrastructure.models.backtest.backtest_run  # noqa: F401  run registry tables (2026-11-18)
from src.infrastructure.models.time_series.time_series import TimeSeriesModel
from src.infrastructure.models.time_series.finance.financial_asset_time_series import FinancialAssetTimeSeriesModel
from src.infrastructure.models.time_series.finance.stock_time_series import StockTimeSeriesModel

# SPX call-spread strategy positions (an existing base_infra table that was registered only when the SPX v1
# algorithm imported it — so Base.metadata, and Alembic, missed it otherwise)
from src.infrastructure.models.finance.strategy_position import StrategyPositionModel  # noqa: F401

# Not part of this registry on purpose: the legacy back-testing models (models.finance.back_testing.*: bars, ticks,
# symbols, enums — never created in the application database, used only by legacy mappers) have their own base,
# LegacyBackTestingBase. ModelBase.metadata = exactly the tables registered here = the schema Alembic manages
# (tests/migrations/test_alembic_migrations.py checks that importing any model module adds nothing to it).

# Portfolio options
CompanySharePortfolioOptionModel



# =============================================================================
# INTEGRATION WITH EXISTING REGISTRY SYSTEM
# =============================================================================

def ensure_models_registered():
    """
    Verifies that all models are properly registered with SQLAlchemy.
    This function integrates with your existing BaseFactory and ModelRegistry system.
    """
    from src.infrastructure.models import ModelBase
    registered = list(ModelBase.registry._class_registry.keys())
    
    # Core models that must be registered for string relationships to work
    required_models = {
        'FinancialEntityModel',
        'CountryModel', 'IndustryModel', 'SectorModel', 'ExchangeModel', 'CompanyModel',
        'FinancialStatementModel', 'BalanceSheetModel', 'IncomeStatementModel', 'CashFlowStatementModel',
        'ShareModel', 'CompanyShareModel',
        'PortfolioModel', 'CompanySharePortfolioModel', 'CompanyShareOptionPortfolioModel', 'CompanySharePortfolioOptionPortfolioModel',
        'HoldingModel', 'CompanyShareOptionPortfolioHoldingModel', 'CompanySharePortfolioOptionPortfolioHoldingModel', 'CompanySharePortfolioPortfolioHoldingModel', 'CompanyShareOptionPortfolioPortfolioHoldingModel', 'IndexFutureOptionModel', 'IndexFutureModel', 'OptionsModel', 'CompanyShareOptionModel',
         'AccountModel', 'OrderModel', 'TransactionModel'
    }
    
    missing = required_models - set(registered)
    if missing:
        raise RuntimeError(f"Critical models not registered: {missing}")
    
    return registered

# Register models immediately on import
try:
    ensure_models_registered()
    print(f"[OK] SQLAlchemy models successfully registered: {len(ModelBase.registry._class_registry)} models")
except RuntimeError as e:
    print(f"[ERROR] SQLAlchemy model registration error: {e}")
    raise

# =============================================================================
# PUBLIC API - Compatible with existing BaseFactory system
# =============================================================================

__all__ = [
    'ModelBase', 'FinancialEntityModel',
    'CountryModel', 'IndustryModel', 'SectorModel', 'ContinentModel',
    'ExchangeModel', 'CompanyModel',
    'FinancialStatementModel', 'BalanceSheetModel', 'IncomeStatementModel', 'CashFlowStatementModel',
    'FinancialAssetModel', 'CurrencyModel', 'CashModel', 'CommodityModel', 'SecurityModel', 'EquityModel',
    'ShareModel', 'CompanyShareModel', 'ETFShareModel',
    'BondModel', 'OptionsModel', 'CompanyShareOptionModel', 'ETFShareOptionModel',
    'IndexFutureOptionModel', 'FutureModel', 'IndexFutureModel','DerivativeModel',
    'ForwardContractModel', 
    'SwapModel',  'SwapLegModel',
    'PortfolioModel','DerivativePortfolioModel','CompanySharePortfolioModel', 'CompanyShareOptionPortfolioModel', 'CompanySharePortfolioOptionPortfolioModel', 'CompanySharePortfolioOptionModel', 'SecurityHoldingModel',
    'CurrencyPortfolioModel', 'CurrencyPortfolioHoldingModel', 'CurrencyPortfolioPortfolioHoldingModel',
    'MarketDataModel', 'InstrumentModel',
    'HoldingModel', 'PortfolioHoldingsModel', 'CompanySharePortfolioHoldingModel', 'CompanyShareOptionPortfolioHoldingModel', 'CompanySharePortfolioOptionPortfolioHoldingModel', 'CompanySharePortfolioPortfolioHoldingModel', 'CompanyShareOptionPortfolioPortfolioHoldingModel', 'DerivativePortfolioHoldingModel','PositionModel','FactorModel','FactorValueModel','FactorValueProvenanceModel','FactorValueLineageModel','FactorDependencyModel',
    'AccountModel', 'OrderModel', 'BrokerOrderModel', 'BrokerExecutionModel', 'TradingDiscrepancyModel', 'TradingControlModel', 'TransactionModel',
    'UniverseModel', 'InvestmentUniverseModel', 'UniverseFinancialAssetModel', 'UniverseFactorModel',
    'UniverseConstituentModel',
    'MLModelModel', 'ModelFeatureModel', 'ModelTrainingModel', 'TrainingMetricModel', 'ModelArtifactModel',
    'StrategyModel', 'StrategyParameterModel', 'StrategyParameterValueModel', 'StrategyExperimentModel',
    'ETFShareOptionPortfolioModel', 'ETFShareOptionPortfolioHoldingModel', 'ETFShareOptionPortfolioPortfolioHoldingModel',
    'ensure_models_registered'
]